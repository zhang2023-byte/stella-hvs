"""Local HTTP controller for the one-action contribution Gold form.

The controller is the importable, GUI-free core of the local expert
form.  The loopback-only HTTP layer wraps ``GoldFormController.handle_request``,
while every scientific gate (PDF-only input, validate-before-save,
explicit expert approval, one JSON per paper and expert) is enforced
here. The unified CLI's gold_annotation workflow drives the same
underlying actions; this controller serves the interactive localhost
form session for one paper and expert.
"""

from __future__ import annotations

import json
import html
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from stella.benchmark.hvs_contribution_gold_form import (
    ContributionGoldFormError,
    annotation_json_path,
    open_or_resume_draft,
    read_annotation_draft,
    resolve_paper_pdf,
    save_expert_annotation,
    save_draft,
    validate_and_lint,
)
from stella.benchmark.contribution_gold_revision import (
    ContributionGoldRevisionError,
    contribution_approved_payload_sha256,
    save_contribution_annotation,
)

WORK_DIR_ENV = "STELLA_GOLD_WORK_DIR"
GOLD_DIR_ENV = "STELLA_GOLD_DIR"


class GoldFormController:
    """Route one expert's form requests for one paper.

    ``root`` is the repository/workspace root carrying the archived
    paper PDF; ``gold_dir`` is the private store root and ``work_dir``
    the annotator-scoped draft area (both default to the documented
    environment locations so tests can inject temporary roots).
    """

    def __init__(
        self,
        *,
        root: Path,
        gold_dir: Path | None = None,
        work_dir: Path | None = None,
        expert: str = "",
        save_context_id: str | None = None,
        supersede_authorized: bool = False,
    ) -> None:
        import os

        self.root = Path(root)
        gold_value = gold_dir or os.environ.get(GOLD_DIR_ENV)
        if gold_value is None:
            raise ContributionGoldFormError(
                "STELLA_GOLD_DIR must identify the external private Gold root"
            )
        self.gold_dir = Path(gold_value).expanduser()
        work_value = work_dir or os.environ.get(WORK_DIR_ENV)
        self.work_dir = (
            Path(work_value).expanduser()
            if work_value
            else self.gold_dir / "work"
        )
        self.expert = expert
        self.save_context_id = save_context_id
        self.supersede_authorized = supersede_authorized is True
        self._approvals: dict[str, dict[str, Any]] = {}
        self._request_lock = threading.RLock()
        if save_context_id is not None:
            from stella.benchmark import contribution_gold_save_state as state

            context, _directory = state.load_save_context(
                gold_dir=self.gold_dir, work_dir=self.work_dir, context_id=save_context_id,
            )
            if not any(key.rsplit("/", 1)[-1] == expert for key in context["targets"]):
                raise ContributionGoldFormError("expert is outside the configured save context")

    def handle_request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        """Pure routing core: (status_code, payload) without any socket."""

        body = body or {}
        segments = [seg for seg in path.strip("/").split("/") if seg]
        if len(segments) < 2 or segments[0] != "papers":
            return 404, {"error": "unknown form route"}
        paper_id = segments[1]
        try:
            with self._request_lock:
                self._check_scope(paper_id)
                if self._paper_pdf(paper_id) is None:
                    raise ContributionGoldFormError("the contribution gold form requires an archived PDF")
                if method == "GET" and len(segments) == 1 + 1:
                    return 200, self._form_document(paper_id)
                if method == "POST" and segments[2:] == ["draft"]:
                    return 200, self._save_draft(paper_id, body)
                if method == "POST" and segments[2:] == ["validate"]:
                    return 200, self._validate(paper_id, body)
                if method == "POST" and segments[2:] == ["save"]:
                    return self._save(paper_id, body)
        except (ContributionGoldFormError, ContributionGoldRevisionError) as error:
            return 422, {"error": str(error)}
        except (OSError, ValueError):
            return 422, {"error": "the selected form artifact is unsafe or unreadable"}
        return 404, {"error": "unknown form route"}

    def _check_scope(self, paper_id: str) -> None:
        from stella.benchmark.hvs_contribution_gold_form import _validated_identity

        _validated_identity(paper_id, self.expert)
        if self.save_context_id is not None:
            from stella.benchmark import contribution_gold_save_state as state

            context, _directory = state.load_save_context(
                gold_dir=self.gold_dir, work_dir=self.work_dir, context_id=self.save_context_id,
            )
            if state.target_key(paper_id, self.expert) not in context["targets"]:
                raise ContributionGoldFormError("paper/expert is outside the configured save context")

    def _form_document(self, paper_id: str) -> dict[str, Any]:
        path, draft = open_or_resume_draft(self.work_dir, paper_id, self.expert)
        pdf = self._paper_pdf(paper_id)
        return {
            "paper_id": paper_id,
            "expert": self.expert,
            "pdf": str(pdf) if pdf else None,
            "draft": draft,
            "draft_path": str(path),
        }

    def _paper_pdf(self, paper_id: str) -> Path | None:
        return resolve_paper_pdf(self.root, paper_id)

    def _save_draft(
        self, paper_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        draft = body.get("draft")
        if not isinstance(draft, dict):
            raise ContributionGoldFormError("draft body must be an object")
        draft = dict(draft)
        draft.setdefault("arxiv_id", paper_id)
        draft.setdefault("annotator", self.expert)
        if draft["arxiv_id"] != paper_id or draft["annotator"] != self.expert:
            raise ContributionGoldFormError("draft identity differs from the selected paper/expert")
        self._approvals.pop(paper_id, None)
        open_or_resume_draft(self.work_dir, paper_id, self.expert)
        return save_draft(draft, self.work_dir)

    def _current_sha(self, paper_id: str) -> str | None:
        from stella.benchmark import contribution_gold_save_state as state

        active = annotation_json_path(self.gold_dir, paper_id, self.expert)
        current = state.read_active(active)
        current_sha = state.digest_bytes(current) if current is not None else None
        if self.save_context_id is not None:
            context, directory = state.load_save_context(
                gold_dir=self.gold_dir, work_dir=self.work_dir, context_id=self.save_context_id,
            )
            ledger, target_dir = state.target_state(context, directory, paper_id, self.expert)
            target = context["targets"][ledger["target"]]
            state.check_git_base(Path(context["repo"]), context["base_commit"], target["relative_path"])
            if ledger.get("pending") is not None:
                raise ContributionGoldFormError("recovery_required: an earlier save is pending")
            if state.verify_chain(context, ledger, target_dir) != current_sha:
                raise ContributionGoldFormError("active canonical differs from the trusted save context")
        return current_sha

    def _validate(self, paper_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        self._approvals.pop(paper_id, None)
        try:
            draft = read_annotation_draft(self.work_dir, paper_id, self.expert)
        except (ContributionGoldFormError, OSError) as error:
            return {
                "paper_id": paper_id,
                "ok": False,
                "errors": [f"draft not loadable: {error}"],
            }
        try:
            result = validate_and_lint(draft)
            approved_sha = contribution_approved_payload_sha256(draft)
            if body is not None and "draft" in body:
                if not isinstance(body["draft"], dict) or (
                    contribution_approved_payload_sha256(body["draft"]) != approved_sha
                ):
                    raise ContributionGoldFormError(
                        "saved draft differs from the visible editor; reload or save before validating"
                    )
            approval = {
                "approved_payload_sha256": approved_sha,
                "expected_current_sha256": self._current_sha(paper_id),
                "save_attempt_id": secrets.token_hex(16),
            }
        except Exception as error:  # noqa: BLE001 - a blocked save is the point
            return {
                "paper_id": paper_id,
                "ok": False,
                "errors": [f"{type(error).__name__}: {error}"],
            }
        if result.get("valid"):
            self._approvals[paper_id] = approval
        return {
            "paper_id": paper_id,
            "ok": bool(result.get("valid")),
            **result,
            **approval,
        }

    def _save(
        self, paper_id: str, body: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        draft = read_annotation_draft(self.work_dir, paper_id, self.expert)
        try:
            gate = validate_and_lint(draft)
        except Exception as error:  # noqa: BLE001 - invalid drafts cannot be approved
            gate = {"valid": False, "errors": [str(error)]}
        if not gate.get("valid"):
            return 422, {
                "error": "validate-before-save gate failed",
                "gate": gate,
            }
        if body.get("expert_approved") is not True:
            return 422, {
                "error": "final save requires explicit expert approval",
            }
        approval = self._approvals.get(paper_id)
        if approval is None or any(
            key not in body or body[key] != value for key, value in approval.items()
        ):
            return 422, {"error": "validate this draft and explicitly approve that exact snapshot first"}
        if contribution_approved_payload_sha256(draft) != approval["approved_payload_sha256"]:
            self._approvals.pop(paper_id, None)
            return 422, {"error": "draft changed after validation; validate and approve it again"}
        if self.save_context_id is not None:
            summary = save_contribution_annotation(
                gold_dir=self.gold_dir, work_dir=self.work_dir,
                context_id=self.save_context_id, paper_id=paper_id, annotator=self.expert,
                draft=draft, approved_payload_sha256=body["approved_payload_sha256"],
                expected_current_sha256=body["expected_current_sha256"],
                expert_approved=True, gold_private=True,
                supersede=self.supersede_authorized, save_attempt_id=body["save_attempt_id"],
                approved_by=self.expert, retain_migration_work=True,
            )
            return 200, summary
        if approval["expected_current_sha256"] is not None:
            return 422, {"error": "final annotation already exists; revision requires a startup save context"}
        summary = save_expert_annotation(
            draft,
            self.gold_dir,
            work_dir=self.work_dir,
            expected_arxiv_id=paper_id,
            expected_annotator=self.expert,
            expert_approved=True,
        )
        return 200, summary


def render_form_http_response(status: int, payload: dict[str, Any]) -> str:
    """Render one controller response as an HTTP body (text, no socket)."""

    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _render_html_form(document: dict[str, Any]) -> str:
    paper_id = html.escape(str(document["paper_id"]))
    expert = html.escape(str(document["expert"]))
    draft = html.escape(
        json.dumps(document["draft"], ensure_ascii=False, indent=2)
    )
    pdf_url = f"/papers/{paper_id}/pdf"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Stella contribution Gold - {paper_id}</title>
<style>
body{{font:14px system-ui;margin:0;display:grid;grid-template-columns:48% 52%;height:100vh}}
iframe{{width:100%;height:100%;border:0}} main{{padding:18px;overflow:auto}}
textarea{{width:100%;height:65vh;font:12px ui-monospace,monospace}}
button{{margin:8px 8px 0 0;padding:8px 12px}} pre{{white-space:pre-wrap}}
</style></head><body>
<iframe src="{pdf_url}" title="paper PDF"></iframe><main>
<h1>Stella contribution Gold</h1><p>Paper: {paper_id} · Expert: {expert}</p>
<textarea id="draft">{draft}</textarea><br>
<button onclick="saveDraft()">Save draft</button>
<button onclick="validateDraft()">Validate draft</button>
<button id="approve" disabled onclick="approveSave()">Approve this version and save</button>
<pre id="result"></pre>
<script>
const api='/api/papers/{paper_id}';
const editor=document.getElementById('draft'), approve=document.getElementById('approve');
let savedText=editor.value, validatedText=null, approval=null;
function clearApproval(){{approval=null;validatedText=null;approve.disabled=true}}
function show(value){{document.getElementById('result').textContent=JSON.stringify(value,null,2)}}
editor.addEventListener('input',clearApproval);
async function request(path, body){{
 const response=await fetch(api+path,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body||{{}})}});
 const value=await response.json();show(value);if(!response.ok)throw new Error(value.error||'Request failed');return value;
}}
async function saveDraft(){{
 clearApproval();const text=editor.value;
 try{{await request('/draft',{{draft:JSON.parse(text)}});savedText=text}}catch(error){{show({{error:error.message}})}}
}}
async function validateDraft(){{
 clearApproval();const text=editor.value;
 if(text!==savedText){{show({{error:'Save the edited draft before validating it.'}});return}}
 try{{const result=await request('/validate',{{draft:JSON.parse(text)}});
  if(result.ok&&editor.value===text&&savedText===text){{
   approval={{approved_payload_sha256:result.approved_payload_sha256,expected_current_sha256:result.expected_current_sha256,save_attempt_id:result.save_attempt_id}};
   validatedText=text;approve.disabled=false;
  }}
 }}catch(error){{show({{error:error.message}})}}
}}
async function approveSave(){{
 if(!approval||editor.value!==validatedText||editor.value!==savedText){{clearApproval();show({{error:'Validate the saved draft before approving this version.'}});return}}
 approve.disabled=true;
 try{{await request('/save',{{...approval,expert_approved:true}});clearApproval()}}
 catch(error){{show({{error:error.message}});approve.disabled=!approval}}
}}
</script></main></body></html>"""


def create_gold_form_server(
    controller: GoldFormController,
    *,
    paper_id: str,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    """Create a loopback form server; the caller owns its lifecycle."""

    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ContributionGoldFormError(
            "the private Gold form may bind only to the loopback interface"
        )
    expected_paper = paper_id
    controller._check_scope(expected_paper)

    class Handler(BaseHTTPRequestHandler):
        server_version = "StellaGoldForm/1"

        def log_message(self, format: str, *args: object) -> None:
            return

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            self._send(
                status,
                render_form_http_response(status, payload).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/":
                self.send_response(302)
                self.send_header("Location", f"/papers/{expected_paper}")
                self.end_headers()
                return
            if path == f"/papers/{expected_paper}":
                status, document = controller.handle_request(
                    "GET", f"/papers/{expected_paper}"
                )
                if status != 200:
                    self._json(status, document)
                    return
                self._send(
                    200,
                    _render_html_form(document).encode("utf-8"),
                    "text/html; charset=utf-8",
                )
                return
            if path == f"/api/papers/{expected_paper}":
                status, document = controller.handle_request(
                    "GET", f"/papers/{expected_paper}"
                )
                self._json(status, document)
                return
            if path == f"/papers/{expected_paper}/pdf":
                pdf = controller._paper_pdf(expected_paper)
                if pdf is None:
                    self._json(404, {"error": "paper PDF is missing"})
                    return
                self._send(200, pdf.read_bytes(), "application/pdf")
                return
            self._json(404, {"error": "unknown form route"})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            prefix = f"/api/papers/{expected_paper}/"
            if not path.startswith(prefix):
                self._json(404, {"error": "unknown form route"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 4 * 1024 * 1024:
                    raise ValueError("request body is too large")
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("request body must be a JSON object")
            except (ValueError, json.JSONDecodeError) as error:
                self._json(400, {"error": str(error)})
                return
            action = path[len(prefix) :]
            status, response = controller.handle_request(
                "POST", f"/papers/{expected_paper}/{action}", body
            )
            self._json(status, response)

    return ThreadingHTTPServer((host, port), Handler)


def serve_gold_form(
    *,
    root: Path,
    paper_id: str,
    expert: str,
    host: str = "127.0.0.1",
    port: int = 8765,
    save_context_id: str | None = None,
    supersede_authorized: bool = False,
) -> None:
    """Serve one private expert session until interrupted."""

    controller = GoldFormController(
        root=root, expert=expert, save_context_id=save_context_id,
        supersede_authorized=supersede_authorized,
    )
    server = create_gold_form_server(
        controller, paper_id=paper_id, host=host, port=port
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
