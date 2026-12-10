"""Run FRAME on the local machine using Python's standard library."""

import argparse
from contextlib import closing
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from hmac import compare_digest
import json
from pathlib import Path
import re
import sqlite3
import sys
from threading import Condition
from time import monotonic, time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
import webbrowser

import accounts
import artifacts
import artifact_views
import canvas_editor
import canvas_bulk
import canvas_views
import chat_plans
import chat_plan_views
import costs
import cost_views
import generation
import governance
import governance_views
import evaluations
import evaluation_views
import industry_packs
import industry_views
import generation_views
import image_worker
import learning
import learning_views
import local_edits
import local_edit_views
import project_views
import projects
import views
import workflow_drafts
import workflow_views
import workflows
import workflow_composition
import workflow_runs

ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / "data" / "frame.sqlite3"
HOST = "127.0.0.1"
PORT = 4317
URL = f"http://{HOST}:{PORT}/"
SESSION_COOKIE = "frame_session"
SESSION_WAIT_SECONDS = 4
SKETCH_PREFIX = "/workspace/sketches/"
CANVAS_EDITOR = re.compile(r"/workspace/sketches/([a-f0-9]{32})/editor/(?:(state|zip|export|logo|text-export|bulk)/)?")
CANVAS_BATCH = re.compile(r"/workspace/canvas-batches/([a-f0-9]{32})/(?:(confirm|cancel)/)?")
PROJECTS = "/workspace/projects/"
PROJECT_ROUTE = re.compile(r"/workspace/projects/([1-9][0-9]{0,17})/(?:assets/(?:([1-9][0-9]{0,17})/(file/)?)?)?")
IMAGES = "/workspace/settings/images/"
CHAT = "/workspace/chat/"
CHAT_BATCH = re.compile(r"/workspace/chat/([a-f0-9]{32})/(confirm|cancel|reference)/")
CHAT_PLAN = re.compile(r"/workspace/plans/([a-f0-9]{32})/(?:(answers|save|keep|confirm|cancel|refresh|reference|status)/)?")
IMAGE_JOB = re.compile(r"/workspace/images/([a-f0-9]{32})/(file|retry)/")
ARCHIVE = "/workspace/artworks/"
ARTWORK = re.compile(r"/workspace/artworks/([a-f0-9]{32})/(?:(thumb|file|download|delete|restore|text|export)/)?")
MASK_EDITOR = re.compile(r"/workspace/artworks/([a-f0-9]{32})/local-edit/(?:(source)/)?")
MASK_JOB = re.compile(r"/workspace/local-edits/([a-f0-9]{32})/(?:(source|mask|status|retry|rejected)/)?")
COSTS = "/workspace/costs/"
WORKFLOWS = "/workspace/workflows/"
WORKFLOW = re.compile(r"/workspace/workflows/([a-f0-9]{32})/(?:(state|link|check|save|history|restore|copy|draft|reference|wrap|pack|insert|run-upload|run)/)?")
WORKFLOW_RUN = re.compile(r"/workspace/workflow-runs/([a-f0-9]{32})/(?:(status|image|trace|report|redo)/)?")
APPROVAL = re.compile(r"/approvals/([a-f0-9]{32})/(?:(image|decide)/)?")
WORKFLOW_TEXT = "/workspace/settings/workflow-text/"
ADMIN_ASSETS = "/workspace/admin-assets/"
ADMIN_PROMPT = re.compile(r"/workspace/admin-assets/prompts/(new|[a-f0-9]{32}|poster|edit|copy|clarify|workflow_image|workflow_draft)/")
ADMIN_WORKFLOW = re.compile(r"/workspace/admin-assets/workflows/([a-f0-9]{32})/")
INDUSTRY = "/workspace/admin-assets/industry/"
INDUSTRY_ITEM = re.compile(r"/workspace/admin-assets/industry/(new|ecommerce|marketing|ads|design|[a-f0-9]{32})/")
EVAL = "/workspace/admin-assets/eval/"
EVAL_SET = re.compile(r"/workspace/admin-assets/eval/sets/(new|import|[a-f0-9]{32})/(?:(quote|export)/)?")
EVAL_RUN = re.compile(r"/workspace/admin-assets/eval/runs/([a-f0-9]{32})/(?:(status|report|rate|draft)/)?")
EVAL_MEDIA = re.compile(r"/workspace/admin-assets/eval/runs/([a-f0-9]{32})/(input|result)/([0-9]{1,2})/")
LEARNING_LESSON = re.compile(r"/workspace/learning/lessons/([a-z0-9-]{1,40})/(?:(flow\.svg|save/))?")
TEMPLATE_RENDER = re.compile(r"/workspace/templates/([a-f0-9]{32})/render/")
OUTPUTS = "/workspace/outputs/"
FORM_BYTES = 262_144
ASSETS = {
    "/frame.css": ("frame.css", "text/css; charset=utf-8"),
    "/frame.js": ("frame.js", "text/javascript; charset=utf-8"),
    "/canvas-editor.js": ("canvas-editor.js", "text/javascript; charset=utf-8"),
    "/canvas-editor.css": ("canvas-editor.css", "text/css; charset=utf-8"),
    "/canvas-layers.js": ("canvas-layers.js", "text/javascript; charset=utf-8"),
    "/local-edit.js": ("local-edit.js", "text/javascript; charset=utf-8"),
    "/workflow.js": ("workflow.js", "text/javascript; charset=utf-8"),
    "/workflow.css": ("workflow.css", "text/css; charset=utf-8"),
    "/workflow-run.js": ("workflow-run.js", "text/javascript; charset=utf-8"),
    "/workflow-input.js": ("workflow-input.js", "text/javascript; charset=utf-8"),
    "/governance.js": ("governance.js","text/javascript; charset=utf-8"),
    "/governance.css": ("governance.css","text/css; charset=utf-8"),
    "/evaluation.js": ("evaluation.js","text/javascript; charset=utf-8"),
    "/learning.js": ("learning.js", "text/javascript; charset=utf-8"),
    "/learning.css": ("learning.css", "text/css; charset=utf-8"),
    "/landing.css": ("landing.css", "text/css; charset=utf-8"),
    "/landing.js": ("landing.js", "text/javascript; charset=utf-8"),
    "/landing/citrus-amber.webp": ("citrus-amber.webp", "image/webp"),
    "/landing/citrus-teal.webp": ("citrus-teal.webp", "image/webp"),
    "/landing/citrus-night.webp": ("citrus-night.webp", "image/webp"),
}


def connect():
    connection = sqlite3.connect(DATABASE, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_storage():
    DATABASE.parent.mkdir(exist_ok=True)
    with closing(connect()) as connection, connection:
        accounts.initialize(connection)
        projects.initialize(connection)
        generation.initialize(connection)
        artifacts.initialize(connection)
        canvas_editor.initialize(connection)
        canvas_bulk.initialize(connection)
        chat_plans.initialize(connection)
        workflows.initialize(connection)
        governance.initialize(connection)
        industry_packs.initialize(connection)
        workflow_runs.initialize(connection)
        evaluations.initialize(connection)
        learning.initialize(connection)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS storage_metadata (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                instance_id TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            INSERT INTO storage_metadata (id, instance_id) VALUES (1, ?)
            ON CONFLICT(id) DO NOTHING
        """, (uuid4().hex,))


def check_storage():
    with closing(sqlite3.connect(f"{DATABASE.as_uri()}?mode=ro", uri=True)) as connection:
        checks = connection.execute("PRAGMA quick_check").fetchall()
        if checks != [("ok",)]:
            raise sqlite3.DatabaseError(f"Storage check failed: {checks}")
        metadata = connection.execute(
            "SELECT instance_id, created_at FROM storage_metadata WHERE id = 1"
        ).fetchone()
        if metadata is None:
            raise sqlite3.DatabaseError("Storage metadata is missing.")
        print(f"Storage OK: {DATABASE}\nInstance: {metadata[0]}\nCreated (UTC): {metadata[1]}")


@dataclass
class Response:
    status: int = 200
    content: str | bytes = ""
    media_type: str = "text/html; charset=utf-8"
    location: str | None = None
    token: str | None = None
    attachment: str | None = None


def redirect(location, token=None, status=303):
    return Response(status=status, location=location, token=token)


class FrameServer(ThreadingHTTPServer):
    def __init__(self, address, handler):
        super().__init__(address, handler)
        self.session_changes = Condition()
        self.session_revision = 0

    def notify_session_changes(self):
        with self.session_changes:
            self.session_revision += 1
            self.session_changes.notify_all()


class FrameHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.serve()

    def do_HEAD(self):
        self.serve()

    def do_POST(self):
        self.serve()

    def log_request(self, code="-", size="-"):
        if self.path.startswith(CHAT + "status/") and str(code) == "200":
            return
        if self.path not in ("/session/", "/session/watch/") or str(code) not in ("200", "401"):
            super().log_request(code, size)

    def send_frame(self, response):
        content = response.content.encode("utf-8") if isinstance(response.content, str) else response.content
        self.send_response(response.status)
        self.send_header("Content-Type", response.media_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        if response.location is not None:
            self.send_header("Location", response.location)
        if response.attachment is not None:
            self.send_header("Content-Disposition", f'attachment; filename="{response.attachment}"')
        if response.token is not None:
            cookie = f"{SESSION_COOKIE}={response.token}; Path=/; HttpOnly; SameSite=Strict"
            if not response.token:
                cookie += "; Max-Age=0"
            self.send_header("Set-Cookie", cookie)
        try:
            self.end_headers()
            if self.command != "HEAD" and content:
                self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # A reload or network interruption can discard a response after its transaction committed.
            self.close_connection = True

    def session_token(self):
        try:
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        cookie = cookies.get(SESSION_COOKIE)
        return cookie.value if cookie and len(cookie.value) == 43 else ""

    def form_fields(self, project_route, path):
        content_type = self.headers.get("Content-Type", "")
        editor = CANVAS_EDITOR.fullmatch(path)
        if editor and editor[2] in ("export","text-export","logo"):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            original_logo = editor[2]=="logo"
            if original_logo:
                if content_type not in ("image/png","image/webp") or not 0 < length <= projects.IMAGE_BYTES:
                    raise accounts.RuleError("透明 Logo 需要 5 MB 以内的 PNG 或 WebP。",413)
            elif content_type != "image/png" or not 0 < length <= canvas_editor.EXPORT_MAX_BYTES:
                raise accounts.RuleError("导出需要 70 MB 以内的 PNG 图片。",413)
            return {"page_context": self.headers.get("X-Frame-Context",""),"blob": self.rfile.read(length),
                    "frame_id":self.headers.get("X-Canvas-Frame",""),"export_id":self.headers.get("X-Canvas-Export",""),
                    "revision":self.headers.get("X-Canvas-Revision",""),"image_id":self.headers.get("X-Canvas-Image",""),
                    "x":self.headers.get("X-Canvas-X",""),"y":self.headers.get("X-Canvas-Y","")}
        workflow_route = WORKFLOW.fullmatch(path)
        workflow_upload = workflow_route and workflow_route[2] in ("reference","run-upload")
        workflow_json = workflow_route and workflow_route[2] in ("link","check","save","restore","draft","wrap","pack","insert","run")
        run_route = WORKFLOW_RUN.fullmatch(path)
        eval_set=EVAL_SET.fullmatch(path)
        eval_run=EVAL_RUN.fullmatch(path)
        json_input = bool((editor and editor[2] or workflow_json or run_route and run_route[2]=="redo" or
                          TEMPLATE_RENDER.fullmatch(path) or eval_set or eval_run and eval_run[2] in ("rate","draft"))
                          and content_type.partition(";")[0] == "application/json")
        multipart = content_type.partition(";")[0] == "multipart/form-data"
        plan_route = CHAT_PLAN.fullmatch(path)
        plan_upload = plan_route and plan_route[2] == "save"
        mask_route = MASK_EDITOR.fullmatch(path)
        mask_upload = mask_route and mask_route[2] is None
        if multipart and not workflow_upload and not plan_upload and not mask_upload and path not in (CHAT + "prepare/", ARCHIVE + "upload/") and (not project_route or not project_route[0].endswith("/assets/")):
            raise accounts.RuleError("上传地址无效。")
        if not multipart and not json_input and content_type.partition(";")[0] != "application/x-www-form-urlencoded":
            raise accounts.RuleError("表单格式无效。")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0:
                raise ValueError
            maximum = FORM_BYTES + projects.IMAGE_BYTES if multipart else (3_000_000 if workflow_json else FORM_BYTES)
            if eval_set and eval_set[1]=="import":
                maximum=96_000_000
            elif eval_set or INDUSTRY_ITEM.fullmatch(path):
                maximum=4_000_000
            if length > maximum:
                message = ("上传内容过大，蒙版最多 5 MB。" if mask_upload else
                           "上传内容过大。参考图片单张最多 5 MB。" if multipart else
                           "表单内容过长，请缩短后再提交。")
                raise accounts.RuleError(message, 413)
            payload = self.rfile.read(length)
            if multipart:
                return self.multipart_fields(content_type, payload, plan_upload, mask_upload)
            raw = payload.decode("utf-8")
            if json_input:
                data = json.loads(raw)
                if not isinstance(data, dict) or not isinstance(data.get("page_context"), str):
                    raise ValueError
                return data
            fields = parse_qs(raw, keep_blank_values=True, max_num_fields=14 if path == IMAGES else 10, errors="strict")
            if any(len(values) != 1 for values in fields.values()):
                raise ValueError
        except accounts.RuleError:
            raise
        except (ValueError, RecursionError):
            raise accounts.RuleError("表单无效或内容过长，请检查后重试。") from None
        return {field: values[0] for field, values in fields.items()}

    def multipart_fields(self, content_type, payload, plan_upload=False, mask_upload=False):
        if "\r" in content_type or "\n" in content_type:
            raise ValueError
        message = BytesParser(policy=policy.default).parsebytes(
            b"Content-Type: " + content_type.encode("ascii") + b"\r\n\r\n" + payload
        )
        if not message.is_multipart() or message.defects:
            raise ValueError
        fields = {}
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            allowed = (name in ("action", "page_context", "title", "description", "image",
                                "project_id", "request_id", "requirement", "size", "count", "scenario",
                                "canvas_id", "parent_id", "config_revision", "authorize_direct")
                       or mask_upload and name in ("revision", "mask_image")
                       or plan_upload and (name in ("revision", "reference", "steps", "styles")
                                           or isinstance(name, str) and re.fullmatch(r"text_[1-9][0-9]{0,17}", name)))
            if not allowed or name in fields or len(fields) >= (30 if plan_upload else 12):
                raise ValueError
            if part.is_multipart() or part.defects:
                raise ValueError
            value = part.get_payload(decode=True)
            if name in ("image", "mask_image"):
                filename = (part.get_filename() or "").replace("\\", "/").split("/")[-1]
                fields[name] = (filename, value)
            else:
                fields[name] = value.decode("utf-8")
        return fields

    def serve(self):
        origin = f"http://{HOST}:{self.server.server_port}"
        if self.headers.get("Host") != f"{HOST}:{self.server.server_port}":
            self.send_frame(Response(403, "请从 FRAME 的本机固定地址访问。"))
            return
        try:
            url = urlsplit(self.path)
            path = url.path
            if url.scheme or url.netloc or not path.startswith("/"):
                raise ValueError
            query = parse_qs(url.query, max_num_fields=10)
        except ValueError:
            self.send_frame(Response(400, "请求地址无效。"))
            return

        writing = self.command == "POST"
        if not writing and path in ASSETS:
            file, media_type = ASSETS[path]
            self.send_frame(Response(content=(views.WEB / file).read_bytes(), media_type=media_type))
            return
        if not writing and path == "/favicon.ico":
            self.send_frame(Response(204))
            return
        if writing and self.headers.get("Origin") != origin:
            self.send_frame(Response(403, "请求来源无效，请在 FRAME 页面内提交。"))
            return

        fields = {}
        token = self.session_token()
        project_route = PROJECT_ROUTE.fullmatch(path)
        if self.command == "GET" and path == "/session/watch/":
            try:
                self.send_frame(self.wait_for_session(token))
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # The browser closed or navigated away while waiting.
                pass
            except sqlite3.Error:
                self.send_frame(Response(503, "暂时无法检查登录状态。"))
            return
        try:
            fields = self.form_fields(project_route, path) if writing else {}
            with closing(connect()) as connection, connection:
                draft_route = writing and WORKFLOW.fullmatch(path)
                read_only = draft_route and draft_route[2] in ("draft","link","check")
                connection.execute("BEGIN IMMEDIATE" if writing and not read_only else "BEGIN")
                user, reason = accounts.session(connection, token)
                if writing:
                    response = self.submit(connection, path, fields, user, reason, token)
                else:
                    response = self.read(connection, path, query, user, reason)
            if writing and response.status == 303 and path in (
                "/logout/", "/workspace/users/status/", "/workspace/password/",
            ):
                # Notify after the transaction commits so waiting clients read the new state.
                self.server.notify_session_changes()
        except accounts.RuleError as error:
            with closing(connect()) as connection, connection:
                connection.execute("BEGIN")
                user, reason = accounts.session(connection, token)
                if not user and path.startswith(("/workspace/","/approvals/")):
                    response = redirect(f"/login/?reason={reason}", token="")
                elif (editor := CANVAS_EDITOR.fullmatch(path)) and editor[2]:
                    response = self.editor_json({"error": str(error)}, error.status)
                elif writing and MASK_EDITOR.fullmatch(path):
                    response = self.editor_json({"error": str(error)}, error.status)
                elif TEMPLATE_RENDER.fullmatch(path):
                    response = self.editor_json({"error":str(error)},error.status)
                elif (writing and EVAL_SET.fullmatch(path)) or ((route:=EVAL_RUN.fullmatch(path)) and route[2] in ("status","rate","draft")):
                    response=self.editor_json({"error":str(error)},error.status)
                elif (route := WORKFLOW_RUN.fullmatch(path)) and route[2] in ("trace","redo","status"):
                    response = self.editor_json({"error": str(error)},error.status)
                elif (route := WORKFLOW.fullmatch(path)) and route[2] in (
                        "state","link","check","save","history","restore","draft","reference","wrap","pack","insert","run-upload","run") and (writing or route[2] != "reference"):
                    response = self.editor_json({"error": str(error)}, error.status)
                else:
                    response = self.form_error(connection, path, fields, user, error)
        except sqlite3.Error:
            response = Response(503, "暂时无法访问本机数据库。请稍后刷新或重试。")
        self.send_frame(response)

    def session_response(self, user, reason):
        context = self.headers.get("X-Frame-Context")
        if user and context is not None and not compare_digest(context.encode(), user["page_context"].encode()):
            return Response(409, json.dumps({"workspace": "/workspace/"}), "application/json")
        login = f"/login/?reason={reason}" if reason else None
        return Response(200 if user else 401, json.dumps({"login": login}), "application/json")

    def wait_for_session(self, token):
        deadline = monotonic() + SESSION_WAIT_SECONDS
        changes = self.server.session_changes
        while True:
            with changes:
                revision = self.server.session_revision
            with closing(connect()) as connection:
                user, reason = accounts.session(connection, token)
            response = self.session_response(user, reason)
            remaining = deadline - monotonic()
            if response.status != 200 or remaining <= 0:
                return response
            until_expired = user["expires_at"] - time()
            # Release the database connection before waiting for account changes.
            with changes:
                changes.wait_for(
                    lambda: revision != self.server.session_revision,
                    timeout=min(remaining, max(0, until_expired)),
                )

    def read(self, connection, path, query, user, reason):
        if path in ("/", "/landing", "/landing/"):
            return Response(content=views.landing(user, accounts.is_initialized(connection)))
        if path == "/session/":
            return self.session_response(user, reason)
        if path in ("/setup/", "/login/"):
            destination = query.get("open", [""])[0]
            onward = f"&open={destination}" if destination in views.LANDING_DESTINATIONS else ""
            if user:
                if destination == "workflow":
                    return redirect("/landing#workflow")
                return redirect(views.LANDING_DESTINATIONS.get(destination, "/workspace/"))
            ready = accounts.is_initialized(connection)
            if path == "/setup/" and ready:
                return redirect("/login/?reason=initialized" + onward)
            if path == "/login/" and not ready:
                return redirect("/setup/?" + onward[1:] if onward else "/setup/")
            code = query.get("reason", [""])[0]
            return Response(content=views.auth(path == "/setup/", views.REASONS.get(code, ""),
                                               error=code in ("expired", "disabled", "password_changed"),
                                               destination=destination))
        if path + "/" in views.SECTIONS:
            return redirect(path + "/", status=308)
        if path=="/approvals/" or APPROVAL.fullmatch(path):
            if not user:
                return redirect(f"/login/?reason={reason}",token="")
            if path=="/approvals/":
                return Response(content=workflow_views.approvals_page(user,workflow_runs.inbox(connection,user)))
            route=APPROVAL.fullmatch(path)
            if route[2]=="image":
                raw=query.get("index",[""])[0]
                if not re.fullmatch(r"[0-9]{1,3}",raw):
                    raise accounts.RuleError("图片索引无效。")
                media,blob=workflow_runs.approval_file(connection,user,route[1],int(raw))
                return Response(content=blob,media_type=media)
            if route[2] is None:
                return Response(content=workflow_views.approval_page(user,workflow_runs.approve_scope(connection,user,route[1])))
        if not path.startswith("/workspace/"):
            return Response(404, "页面不存在。")
        if not user:
            return redirect(f"/login/?reason={reason}", token="")
        if path.startswith(learning.ROOT):
            return self.read_learning(connection, path, query, user)
        if path == "/workspace/":
            project_id = query.get("project", [""])[0]
            base_id = query.get("base", [""])[0]
            return self.image_chat(connection, user, project_id, base_id=base_id,canvas_id=query.get("canvas",[""])[0])
        if path == IMAGES:
            accounts.require_admin(user)
            message = "图片服务配置已保存。" if query.get("notice") == ["saved"] else ""
            return Response(content=generation_views.settings_page(user, generation.settings(connection), message,
                            bailian_preset=query.get("preset") == ["bailian"]))
        if path==ADMIN_ASSETS:
            accounts.require_admin(user)
            tab=query.get("tab",[""])[0]
            rows=(governance.logs(connection,user) if tab=="logs" else governance.workflow_assets(connection,user)
                  if tab=="workflows" else governance.prompts(connection,user,tab=="trash"))
            return Response(content=governance_views.home(user,rows,tab))
        if path==INDUSTRY or INDUSTRY_ITEM.fullmatch(path):
            accounts.require_admin(user)
            if path==INDUSTRY:
                return Response(content=industry_views.library(user,industry_packs.list_packs(connection)))
            key=INDUSTRY_ITEM.fullmatch(path)[1]
            raw=query.get("version",[""])[0]
            row=None if key=="new" else industry_packs.lookup(connection,key,self.number(raw) if raw else None)
            if row and query.get("export")==["1"]:
                return self.download_json(row["definition"],"frame-industry.json")
            history=industry_packs.history(connection,key) if row else []
            return Response(content=industry_views.detail(user,row,history,saved=query.get("saved")==["1"]))
        if path==EVAL or path.startswith(EVAL):
            return self.read_eval(connection,user,path,query)
        if route:=ADMIN_PROMPT.fullmatch(path):
            version=query.get("version",[""])[0]
            return self.admin_prompt(connection,user,route[1],self.number(version) if version else None,
                                     message="已保存，版本与操作记录已更新。" if query.get("saved")==["1"] else "")
        if route:=ADMIN_WORKFLOW.fullmatch(path):
            return self.admin_workflow(connection,user,route[1],message="治理设置或版本已保存。" if query.get("saved")==["1"] else "")
        if path=="/workspace/templates/":
            project=self.number(query.get("project",[""])[0])
            return self.editor_json({"templates":governance.available(connection,user,project)})
        if path == WORKFLOW_TEXT:
            accounts.require_admin(user)
            message = "文案模型设置已保存。" if query.get("notice")==["saved"] else ""
            return Response(content=workflow_views.text_settings(user,workflow_drafts.settings(connection,public=True),message))
        if path == WORKFLOWS:
            kind = "module" if query.get("tab")==["modules"] else "flow"
            raw_project = query.get("project",[""])[0]
            project = (projects.get_project(connection,user,self.number(raw_project)) if raw_project else
                       projects.current_project(connection,user))
            return Response(content=workflow_views.library(user,workflows.list_owned(connection,user,kind),kind,project))
        if route := WORKFLOW.fullmatch(path):
            return self.read_workflow(connection,user,route[1],route[2],query)
        if route := WORKFLOW_RUN.fullmatch(path):
            if route[2]=="image":
                media,data=workflow_runs.result_file(connection,user,route[1],query.get("id",[""])[0])
                attachment="frame-trace."+artifacts.MIME_SUFFIX[media] if query.get("download")==["1"] else None
                return Response(content=data,media_type=media,attachment=attachment)
            if route[2]=="status":
                return self.editor_json(workflow_runs.report(connection,user,route[1]))
            if route[2]=="trace":
                idx=query.get("idx",[""])[0]
                if not re.fullmatch(r"[0-9]{1,3}",idx):
                    raise accounts.RuleError("节点索引无效。")
                return self.editor_json(workflow_runs.evidence(connection,user,route[1],
                                        workflows.resource(query.get("run",[""])[0],"运行"),int(idx)))
            if route[2]=="report":
                report=workflow_runs.report(connection,user,route[1])
                report["evidence"]=workflow_runs.evidence(connection,user,route[1])
                return Response(content=json.dumps(report,ensure_ascii=False,indent=2),
                                media_type="application/json; charset=utf-8",attachment="frame-evaluation.json")
            return Response(content=workflow_views.run_page(user,route[1],workflow_runs.report(connection,user,route[1])))
        if path==CHAT+"workflows/":
            project=self.number(query.get("project",[""])[0])
            projects.get_project(connection,user,project)
            flows=[dict(row) for row in connection.execute("""SELECT id,title,revision FROM workflows
                    WHERE owner_id=? AND project_id=? AND kind='flow' AND enabled=1 AND revision>0 ORDER BY updated_at DESC""",(user["id"],project))]
            canvases=[{"id":row["id"],"title":row["title"]} for row in accounts.list_sketches(connection,user,project)]
            return self.editor_json({"flows":flows,"canvases":canvases})
        if path == COSTS:
            try:
                values = costs.filters(query)
            except accounts.RuleError as error:
                values = costs.filters({})
                return Response(error.status,cost_views.page(user,costs.report(connection,user,values),values,str(error)))
            return Response(content=cost_views.page(user,costs.report(connection,user,values),values))
        if path == CHAT + "status/":
            project = projects.get_project(connection, user, self.number(query.get("project", [""])[0]))
            return Response(content=json.dumps(self.generation_chunks(connection, user, project["id"]), ensure_ascii=False),
                            media_type="application/json; charset=utf-8")
        if route := CHAT_PLAN.fullmatch(path):
            plan = chat_plans.read(connection, user, route[1])
            if route[2] is None:
                return self.chat_plan_page(connection, user, plan, edit=query.get("edit") == ["1"],
                                           notice="计划已保存。" if query.get("saved") == ["1"] else "")
            if route[2] == "reference":
                media, data = chat_plans.preview_reference(connection, user, plan,
                                                          query.get("revision", [""])[0], query.get("source", [""])[0])
                return Response(content=data, media_type=media)
            if route[2] == "status" and plan["state"] == "executed":
                rows = generation_views.query_results(connection, user, plan["project_id"], batch_id=plan["batch_id"])
                return self.editor_json({"html": chat_plan_views.progress(user, plan, rows),
                                         "active": plan["execution_state"] in ("queued", "running")})
        if route := CHAT_BATCH.fullmatch(path):
            if route[2] == "reference":
                picture = generation.read_reference(connection, user, route[1])
                if picture is not None:
                    media, blob = picture
                    return Response(content=blob, media_type=media)
                raise accounts.RuleError("这个任务未使用参考图。", 404)
        if route := IMAGE_JOB.fullmatch(path):
            if route[2] == "file":
                job = generation.job_scope(connection, user, route[1])
                if job["state"] == "completed":
                    media, blob = artifacts.file_for(connection,user,route[1])
                    return Response(content=blob, media_type=media)
                raise accounts.RuleError("这张图还未生成。", 409)
        if path == OUTPUTS:
            return self.artwork_gallery(connection,user,query)
        if path == ARCHIVE + "trash/":
            return self.artwork_trash(connection,user,query)
        if route := MASK_EDITOR.fullmatch(path):
            artwork = artifacts.metadata(connection,user,route[1])
            if route[2] == "source":
                return self.mask_source(connection, user, artwork["id"], (artwork["width"],artwork["height"]))
            return Response(content=local_edit_views.page(user, artwork=artwork, config=generation.settings(connection)))
        if route := MASK_JOB.fullmatch(path):
            row = local_edits.read_job(connection, user, route[1])
            return self.mask_job_page(connection,user,row,route[2])
        if route := ARTWORK.fullmatch(path):
            action = route[2]
            if action is None:
                return self.artwork_preview(connection,user,route[1],query)
            if action in ("thumb","file","download"):
                media, blob = artifacts.file_for(connection,user,route[1],thumb=action == "thumb")
                if action=="download":
                    media,blob=workflow_runs.rendered_file(connection,route[1]) or (media,blob)
                download = f'frame-{route[1]}.{artifacts.MIME_SUFFIX[media]}' if action == "download" else None
                return Response(content=blob,media_type=media,attachment=download)
        if path == "/workspace/users/":
            message = {"created": "成员已创建。", "admin": "管理员已创建。", "enabled": "成员已重新启用。",
                       "disabled": "成员已停用，已有会话已失效。"}.get(query.get("notice", [""])[0], "")
            return Response(content=views.users(user, accounts.list_users(connection, user), message))
        if path == "/workspace/password/":
            message = "密码已更新，其他会话已失效。" if query.get("notice") == ["saved"] else ""
            return Response(content=views.password(user, message))
        if path == PROJECTS:
            selected = projects.current_project(connection, user)
            message = {"trashed": "项目已移入回收站。",
                       "workflow-project": "请先创建或恢复一个项目，再为它新建工作流。"}.get(
                           query.get("notice", [""])[0], "")
            return Response(content=project_views.project_list(user, projects.list_projects(connection, user), selected, message,
                                                                industry=industry_packs.list_packs(connection,True)))
        if path == PROJECTS + "trash/":
            message = "素材已恢复。" if query.get("notice") == ["restored"] else ""
            return self.project_trash(connection, user, message)
        if route := PROJECT_ROUTE.fullmatch(path):
            project_id = int(route[1])
            if route[2] and route[3]:
                asset = projects.get_asset(connection, user, int(route[2]), project_id, payload=True)
                if asset["kind"] != "image":
                    raise accounts.RuleError("这个素材没有图片文件。", 404)
                return Response(content=asset["payload"], media_type=asset["media_type"])
            if path == f"{PROJECTS}{project_id}/":
                notes = {
                    "created": "项目已创建。", "saved": "项目背景已保存。", "restored": "项目已恢复。",
                    "material": "素材已添加。", "changed": "素材状态已更新。",
                    "industry": "项目行业已更新。",
                }
                return self.project_page(connection, user, project_id, notes.get(query.get("notice", [""])[0], ""))
        if path == "/workspace/canvas/":
            project = projects.current_project(connection, user)
            rows = accounts.list_sketches(connection, user, project["id"]) if project else ()
            last = canvas_editor.recent(connection,user,project["id"]) if project else None
            return Response(content=views.sketches(user, path, project, rows,recent=last))
        if editor := CANVAS_EDITOR.fullmatch(path):
            sketch = accounts.get_sketch(connection,user,editor[1])
            if editor[2] == "state":
                return self.editor_json(canvas_editor.scene(connection,user,sketch))
            if editor[2] is None:
                return Response(content=canvas_views.page(user,sketch,generation.settings(connection)["size"],
                                canvas_bulk.workflow_choices(connection,user,sketch["project_id"])))
            if editor[2] == "logo":
                logo = connection.execute("SELECT media,data FROM canvas_logos WHERE id=? AND canvas_id=?",
                                         (query.get("id",[""])[0],sketch["id"])).fetchone()
                if logo is None:
                    raise accounts.RuleError("此 Logo 不属于当前画布。",403)
                return Response(content=logo["data"],media_type=logo["media"])
            raise accounts.RuleError("请选择要打包的图片。")
        if route := CANVAS_BATCH.fullmatch(path):
            if route[2] is None:
                return Response(content=canvas_views.bulk_page(user,canvas_bulk.get_plan(connection,user,route[1])))
        if path.startswith(SKETCH_PREFIX):
            sketch_id = path.removeprefix(SKETCH_PREFIX).removesuffix("/")
            sketch = accounts.get_sketch(connection, user, sketch_id)
            message = "画布已移到所选项目。" if query.get("notice") == ["moved"] else ""
            return self.sketch_page(connection, user, sketch, message)
        if path in views.SECTIONS:
            return Response(content=views.workspace(user, path))
        raise accounts.RuleError("页面不存在。", 404)

    def submit(self, connection, path, fields, user, reason, token):
        destination = fields.get("open", "")
        onward = f"&open={destination}" if destination in views.LANDING_DESTINATIONS else ""
        if path == "/setup/":
            if accounts.is_initialized(connection):
                return redirect("/login/?reason=initialized" + onward)
            user_id = accounts.create_user(connection, fields.get("username", ""), fields.get("password", ""))
            projects.ensure_home(connection, user_id)
            return self.finish_login(connection, accounts.open_session(connection, user_id), destination, fields)
        if path == "/login/":
            if not accounts.is_initialized(connection):
                return redirect("/setup/?" + onward[1:] if onward else "/setup/")
            name = fields.get("username", "").strip().lower()
            try:
                session_token = accounts.login(connection, name, fields.get("password", ""))
            except accounts.RuleError as error:
                # Persist the failed attempt even when the response is an error.
                username = name if accounts.USERNAME.fullmatch(name) else ""
                return Response(error.status, views.auth(message=str(error), error=True, username=username,
                                                       destination=destination, request_id=fields.get("request_id", "")))
            return self.finish_login(connection, session_token, destination, fields)
        if not user:
            return redirect(f"/login/?reason={reason}" + (onward if path == WORKFLOWS+"new/" else ""), token="")
        if not compare_digest(fields.get("page_context", "").encode(), user["page_context"].encode()):
            if path.startswith(learning.ROOT) and self.headers.get("Accept") == "application/json":
                return self.editor_json({"error": "登录会话已切换。请重新打开学习后台再保存。"}, 409)
            return Response(409, views.denied(user, "登录会话已切换。请重新打开工作台再操作。", 409))
        if (lesson_route := LEARNING_LESSON.fullmatch(path)) and lesson_route[2] == "save/":
            field = fields.get("field", "")
            revision = learning.save(connection, user, lesson_route[1], field,
                                     fields.get("value", ""), fields.get("revision", ""))
            if self.headers.get("Accept") == "application/json":
                return self.editor_json({"revision": revision})
            return redirect(f"{learning.ROOT}lessons/{lesson_route[1]}/?saved={field}")
        if path == "/logout/":
            accounts.sign_out(connection, token)
            return redirect("/login/?reason=signed_out", token="")
        if (route:=APPROVAL.fullmatch(path)) and route[2]=="decide":
            workflow_runs.decide(connection,user,route[1],fields)
            return redirect(f"/approvals/{route[1]}/")
        if (route:=WORKFLOW_RUN.fullmatch(path)) and route[2]=="redo":
            error=workflow_runs.redo(connection,user,route[1],fields)
            return self.editor_json({"error":error},409) if error else self.editor_json({"ok":True})
        if path == IMAGES:
            generation.store_settings(connection, user, fields)
            return redirect(IMAGES + "?notice=saved")
        if route:=ADMIN_PROMPT.fullmatch(path):
            key=governance.save(connection,user,None if route[1]=="new" else route[1],fields)
            return redirect(f"{ADMIN_ASSETS}prompts/{key}/?saved=1")
        if route:=INDUSTRY_ITEM.fullmatch(path):
            key=industry_packs.save(connection,user,None if route[1]=="new" else route[1],fields)
            return redirect(f"{INDUSTRY}{key}/?saved=1")
        if path.startswith(EVAL):
            return self.submit_eval(connection,user,path,fields)
        if route:=ADMIN_WORKFLOW.fullmatch(path):
            key=route[1]
            if fields.get("action")=="export":
                payload=governance.export_workflow(connection,user,key)
                return Response(content=json.dumps(payload,ensure_ascii=False,indent=2),media_type="application/json; charset=utf-8",
                                attachment=f"frame-{key}.json")
            governance.change_workflow(connection,user,key,fields)
            return redirect(f"{ADMIN_ASSETS}workflows/{key}/?saved=1")
        if route:=TEMPLATE_RENDER.fullmatch(path):
            project=fields.get("project")
            if type(project) is not int or project<=0:
                raise accounts.RuleError("项目编号无效。")
            return self.editor_json({"text":governance.render(connection,user,project,route[1],fields.get("revision"),
                                                               fields.get("values"))})
        if path == WORKFLOW_TEXT:
            workflow_drafts.store(connection,user,fields)
            return redirect(WORKFLOW_TEXT+"?notice=saved")
        if path == WORKFLOWS+"new/":
            if destination == "workflow":
                return redirect(self.new_landing_workflow(connection, user, fields.get("request_id")))
            key = workflows.create(connection,user,fields.get("request_id"),fields.get("kind"),
                                   self.number(fields.get("project_id","")))
            return redirect(f"{WORKFLOWS}{key}/")
        if route := WORKFLOW.fullmatch(path):
            return self.submit_workflow(connection,user,route[1],route[2],fields)
        if (route := MASK_EDITOR.fullmatch(path)) and route[2] is None:
            artwork = artifacts.metadata(connection, user, route[1])
            key = local_edits.prepare(connection, user, artwork, fields)
            return self.editor_json({"location": f"/workspace/local-edits/{key}/"}, 201)
        if (route := MASK_JOB.fullmatch(path)) and route[2] == "retry":
            row = local_edits.read_job(connection, user, route[1])
            generation.retry(connection,user,row["id"],fields.get("attempt",""))
            return redirect(f"/workspace/local-edits/{route[1]}/")
        if path == CHAT + "prepare/":
            project_id = self.number(fields.get("project_id", ""))
            plan_id = chat_plans.start(connection, user, project_id, fields)
            return redirect(f"/workspace/plans/{plan_id}/")
        if route := CHAT_PLAN.fullmatch(path):
            if route[2] in ("answers","save","keep","confirm","cancel","refresh"):
                chat_plans.submit(connection, user, route[1], fields, route[2])
                suffix = "?saved=1" if route[2] in ("save","keep") else ""
                return redirect(f"/workspace/plans/{route[1]}/{suffix}")
        if path == ARCHIVE + "upload/":
            project_id = self.number(fields.get("project_id",""))
            artifact_id = artifacts.upload(connection,user,project_id,fields.get("canvas_id",""),
                                           fields.get("image",("",b"")),fields.get("description",""))
            return redirect(f"{ARCHIVE}{artifact_id}/?notice=uploaded")
        if route := ARTWORK.fullmatch(path):
            return self.submit_artwork(connection,user,route[1],route[2],fields)
        if route := CHAT_BATCH.fullmatch(path):
            if route[2] in ("confirm", "cancel"):
                project_id = generation.confirm(connection, user, route[1], cancel=route[2] == "cancel")
                return redirect(f"/workspace/?project={project_id}")
        if route := IMAGE_JOB.fullmatch(path):
            if route[2] == "retry":
                project_id = generation.retry(connection, user, route[1], fields.get("attempt", ""))
                return redirect(f"/workspace/?project={project_id}")
        if path == "/workspace/users/":
            role=fields.get("role","member")
            user_id = accounts.create_user(connection, fields.get("username", ""), fields.get("password", ""), actor=user,role=role)
            projects.ensure_home(connection, user_id)
            return redirect("/workspace/users/?notice="+("admin" if role=="admin" else "created"))
        if path == "/workspace/users/status/":
            accounts.require_admin(user)
            target = fields.get("id", "")
            active = fields.get("active")
            if not (target.isascii() and target.isdecimal() and len(target) <= 18 and active in ("0", "1")):
                raise accounts.RuleError("成员或状态无效。")
            accounts.set_user_active(connection, user, int(target), active == "1")
            return redirect(f"/workspace/users/?notice={'enabled' if active == '1' else 'disabled'}")
        if path == "/workspace/password/":
            replacement = accounts.change_password(connection, user, fields.get("current", ""),
                                                   fields.get("new", ""), fields.get("confirmation", ""))
            return redirect("/workspace/password/?notice=saved", replacement)
        if path == "/workspace/canvas/":
            sketch_id = fields.get("request_id", "")
            project_id = self.number(fields.get("project_id", ""))
            projects.get_project(connection, user, project_id)
            accounts.save_sketch(connection, user, sketch_id, project_id, fields.get("title", ""), fields.get("stroke", ""))
            return redirect(f"{SKETCH_PREFIX}{sketch_id}/")
        if editor := CANVAS_EDITOR.fullmatch(path):
            sketch = accounts.get_sketch(connection,user,editor[1])
            if editor[2] == "state":
                return self.editor_json(canvas_editor.update(connection,user,sketch,fields))
            if editor[2] == "zip":
                packed = canvas_editor.zip_images(connection,user,sketch,fields.get("selected"))
                return Response(content=packed,media_type="application/zip",attachment="frame-images.zip")
            if editor[2] == "export":
                image = canvas_editor.archive_composite(connection,user,sketch,fields["frame_id"],fields["export_id"],
                                                      fields["revision"],fields["blob"])
                return self.editor_json({"download": f"{ARCHIVE}{image}/download/"})
            if editor[2] == "text-export":
                image = canvas_editor.archive_image_text(connection,user,sketch,fields["image_id"],fields["export_id"],
                                                       fields["revision"],fields["blob"])
                return self.editor_json({"download": f"{ARCHIVE}{image}/download/"})
            if editor[2] == "logo":
                try:
                    x,y,revision = float(fields["x"]),float(fields["y"]),int(fields["revision"])
                except ValueError:
                    raise accounts.RuleError("Logo 位置无效。") from None
                return self.editor_json(canvas_editor.add_logo(connection,user,sketch,revision,fields["blob"],x,y))
            if editor[2] == "bulk":
                plan = canvas_bulk.prepare(connection,user,sketch,fields)
                return self.editor_json({"location":f"/workspace/canvas-batches/{plan}/"})
            raise accounts.RuleError("画布操作无效。")
        if route := CANVAS_BATCH.fullmatch(path):
            if route[2] in ("confirm","cancel"):
                canvas_bulk.finalize(connection,user,route[1],cancel=route[2]=="cancel")
                return redirect(f"/workspace/canvas-batches/{route[1]}/")
        if path.startswith(SKETCH_PREFIX):
            sketch_id = path.removeprefix(SKETCH_PREFIX).removesuffix("/")
            projects.move_sketch(connection, user, sketch_id, self.number(fields.get("source", "")),
                                 self.number(fields.get("destination", "")))
            return redirect(f"{SKETCH_PREFIX}{sketch_id}/?notice=moved")
        if path == PROJECTS or (route := PROJECT_ROUTE.fullmatch(path)):
            return self.submit_project(connection, user, path, None if path == PROJECTS else route, fields)
        raise accounts.RuleError("页面不存在。", 404)

    @staticmethod
    def new_landing_workflow(connection, user, request_id):
        project = projects.current_project(connection, user)
        if project is None:
            return PROJECTS + "?notice=workflow-project"
        key = workflows.create(connection, user, request_id, "flow", project["id"])
        return f"{WORKFLOWS}{key}/"

    def finish_login(self, connection, session_token, destination, fields):
        location = views.LANDING_DESTINATIONS.get(destination, "/workspace/")
        if destination == "workflow":
            user, _ = accounts.session(connection, session_token)
            request_id = fields.get("request_id", "")
            location = self.new_landing_workflow(connection, user, request_id if workflows.RESOURCE.fullmatch(request_id) else uuid4().hex)
        return redirect(location, session_token)

    @staticmethod
    def editor_json(payload, status=200):
        return Response(status,json.dumps(payload,ensure_ascii=False),media_type="application/json; charset=utf-8")

    @staticmethod
    def download_json(payload,name):
        return Response(content=json.dumps(payload,ensure_ascii=False,indent=2),media_type="application/json; charset=utf-8",
                        attachment=name)

    def read_learning(self, connection, path, query, user):
        lessons = learning.visible(user)
        if path == learning.ROOT:
            search = query.get("q", [""])[0].strip()[:100]
            return Response(content=learning_views.library(user, lessons, learning.states(connection, user), search))
        if path == learning.ROOT + "requirements/":
            return Response(content=learning_views.document(user, lessons))
        if path == learning.ROOT + "requirements/download/":
            origin = f"http://{HOST}:{self.server.server_port}"
            return Response(content=learning_views.export(lessons, origin),
                            attachment="FRAME-product-requirements.html")
        if (route := LEARNING_LESSON.fullmatch(path)) and route[2] != "save/":
            lesson = learning.require_lesson(user, route[1])
            if route[2] == "flow.svg":
                name = f"FRAME-{lesson.key}-flow.svg" if query.get("download") == ["1"] else None
                return Response(content=learning_views.flow(lesson), media_type="image/svg+xml; charset=utf-8",
                                attachment=name)
            return Response(content=learning_views.detail(
                user, lesson, learning.record(connection, user, lesson.key), lessons, saved=query.get("saved", [""])[0]))
        raise accounts.RuleError("学习页面不存在。", 404)

    def read_eval(self,db,user,path,query):
        accounts.require_admin(user)
        if path==EVAL:
            return Response(content=evaluation_views.library(user,*evaluations.dashboard(db,user)))
        if path==EVAL+"artworks/":
            project=projects.get_project(db,user,self.number(query.get("project",[""])[0]))
            artwork=[dict(r) for r in db.execute("""
                SELECT a.id,a.description AS title FROM image_archive a JOIN sketches s ON s.id=a.canvas_id
                WHERE a.owner_id=? AND s.project_id=? AND a.reference_only=0 AND a.removed_at IS NULL
                ORDER BY a.rowid DESC""",(user["id"],project["id"]))]
            material=[{"id":"asset:"+str(v["id"]),"title":"项目素材 · "+v["title"]}
                      for v in projects.list_assets(db,user,project["id"]) if v["kind"]=="image"]
            return self.editor_json({"artifacts":artwork+material})
        if route:=EVAL_MEDIA.fullmatch(path):
            media,blob=evaluations.media(db,user,route[1],route[2],int(route[3]))
            return Response(content=blob,media_type=media)
        if route:=EVAL_SET.fullmatch(path):
            key,action=route[1],route[2]
            if action=="export":
                return self.download_json(evaluations.export_set(db,user,key),"frame-evaluation-set.json")
            if action:
                raise accounts.RuleError("评测页面不存在。",404)
            row=None if key in ("new","import") else evaluations.authorized(db,user,"eval_sets",key)
            versions=[dict(asset=r["id"],version=r["revision"],title=json.loads(r["payload"])["title"])
                      for r in db.execute("SELECT asset_id AS id,revision,payload FROM prompt_revisions ORDER BY rowid DESC")]
            return Response(content=evaluation_views.set_page(user,row,projects.list_projects(db,user),versions,
                                                               mode="import" if key=="import" else "edit"))
        if route:=EVAL_RUN.fullmatch(path):
            key,action=route[1],route[2]
            data=evaluations.report(db,user,key)
            if action=="status":
                return self.editor_json(data)
            if action=="report":
                return self.download_json(data,"frame-offline-comparison.json")
            if not action:
                return Response(content=evaluation_views.run_page(user,data))
        raise accounts.RuleError("评测页面不存在。",404)

    def submit_eval(self,db,user,path,fields):
        accounts.require_admin(user)
        if route:=EVAL_SET.fullmatch(path):
            key,action=route[1],route[2]
            if action=="quote":
                run=evaluations.quote(db,user,key,fields)
                return self.editor_json({"location":f"{EVAL}runs/{run}/"})
            if not action:
                saved=evaluations.save_set(db,user,fields,None if key in ("new","import") else key,importing=key=="import")
                return self.editor_json({"location":f"{EVAL}sets/{saved}/"})
        if route:=EVAL_RUN.fullmatch(path):
            key,action=route[1],route[2]
            if action=="rate":
                index=workflows.bounded_int(fields.get("n"),0,23,"单元")
                evaluations.rate(db,user,key,index,fields)
                return self.editor_json({"saved":True})
            if action=="draft":
                draft=evaluations.shortlist(db,user,key,fields.get("candidate"))
                return self.editor_json({"location":f"{ADMIN_ASSETS}prompts/{draft}/"})
            if not action:
                command=fields.get("action")
                if command=="requote":
                    key=evaluations.requote(db,user,key)
                elif command=="confirm":
                    count=fields.get("calls","")
                    evaluations.confirm(db,user,key,int(count) if re.fullmatch(r"[0-9]{1,2}",count) else None)
                elif command=="stop":
                    evaluations.stop(db,user,key)
                else:
                    raise accounts.RuleError("评测操作无效。")
                return redirect(f"{EVAL}runs/{key}/")
        raise accounts.RuleError("评测操作不存在。",404)

    def admin_prompt(self, db,user,key,version=None,*,message="",error="",status=200,fields=None):
        accounts.require_admin(user)
        row=governance.prompt_row(db,key,version) if key!="new" else None
        history=governance.prompt_history(db,key) if row else ()
        projects_list={r["id"]:r["title"]+" · "+r["username"] for r in db.execute("""
            SELECT p.id,p.title,u.username FROM projects p JOIN users u ON u.id=p.owner_id
            WHERE p.trashed_at IS NULL ORDER BY p.title,p.id""")}
        return Response(status,governance_views.prompt(user,row,history,projects_list,message,error,fields))

    def admin_workflow(self,db,user,key,*,error="",message="",status=200):
        row=governance.workflow_asset(db,user,key)
        history=workflows.history(db,{"id":row["owner_id"]},key)
        return Response(status,governance_views.workflow(user,row,history,error,message))

    def read_workflow(self, connection, user, key, action, query):
        if action == "history":
            return self.editor_json({"versions":workflows.history(connection,user,key)})
        if action == "reference":
            ref = workflows.resource(query.get("id",[""])[0],"参考图")
            media,data = workflows.read_reference(connection,user,key,ref)
            return Response(content=data,media_type=media)
        if action not in (None,"state"):
            raise accounts.RuleError("工作流操作不存在。",404)
        raw = query.get("version",[""])[0]
        preview = self.number(raw) if raw else None
        row,snapshot = workflows.version(connection,user,key,preview)
        if action is None:
            return Response(content=workflow_views.editor(user,row,preview))
        definitions = workflows.reference_names(connection,key,snapshot["graph"]["references"])
        return self.editor_json({
            "snapshot":snapshot, "revision":row["revision"] if preview is None else preview, "references":definitions,
            "projects":[{"id":p["id"],"title":p["title"]} for p in projects.list_projects(connection,user)],
            "types":workflows.TYPES,"sizes":workflows.SIZES,"purposes":workflows.PURPOSES,
            "has_model":bool(workflow_drafts.settings(connection,public=True)["enabled"]),
            "loop_types":workflows.LOOP_TYPES,"kind":row["kind"],
            "image_mode":generation.settings(connection)["mode"],
            "modules":[dict(module) for module in workflows.list_owned(connection,user,"module") if module["enabled"]],
            "enabled":bool(row["enabled"]),
            "runs":workflow_runs.recent(connection,user,key),
        })

    def submit_workflow(self, connection, user, key, action, fields):
        row = workflows.owned(connection,user,key)
        if action=="copy":
            copy = workflows.clone(connection,user,key,fields.get("request_id"),fields.get("kind"))
            return redirect(f"{WORKFLOWS}{copy}/")
        if action=="reference":
            name,blob = fields.get("image",("",b""))
            return self.editor_json(workflows.add_reference(connection,user,key,name,blob),201)
        if action=="run-upload":
            name,blob=fields.get("image",("",b""))
            return self.editor_json({"id":workflow_runs.upload(connection,user,key,name,blob)},201)
        if action=="run":
            batch=workflow_runs.prepare(connection,user,key,fields)
            return self.editor_json({"location":f"/workspace/workflow-runs/{batch}/"},201)
        if action=="wrap":
            snapshot,selected=workflow_composition.wrap(connection,user,key,fields.get("snapshot"),fields.get("selected"))
            return self.editor_json({"snapshot":snapshot,"selected":selected})
        if action=="pack":
            dest=workflow_composition.pack(connection,user,key,fields.get("snapshot"),fields.get("selected"),
                                           fields.get("title"),fields.get("id"))
            return self.editor_json({"location":f"{WORKFLOWS}{dest}/"})
        if action=="insert":
            snapshot,inserted=workflow_composition.insert(connection,user,key,fields.get("snapshot"),fields.get("module"),
                                                           fields.get("module_revision"),fields.get("anchor"),fields.get("replace"))
            refs=workflows.reference_names(connection,key,snapshot["graph"]["references"])
            return self.editor_json({"snapshot":snapshot,"inserted":inserted,"references":refs})
        if action=="draft":
            cfg = dict(workflow_drafts.settings(connection))
            guidance=governance.system_text(governance.system_snapshot(connection),"workflow_draft")
            # A model request has no persistent mutation and must not hold the local write lock.
            connection.commit()
            return self.editor_json(workflow_drafts.draft(cfg,fields.get("description"),fields.get("engine"),guidance))
        if action in ("link","check"):
            validated = workflows.validate_snapshot(connection,user,key,fields.get("snapshot"),
                                                     fields.get("edge") if action=="link" else None)
            if action=="link" and fields.get("edge") is None:
                raise accounts.RuleError("请选择两个端口连线。")
            return self.editor_json({"snapshot":validated,"report":workflows.diagnostics(validated["graph"])})
        if action=="restore":
            target = workflows.bounded_int(fields.get("target"),1,row["revision"],"历史版本")
            _,snapshot = workflows.version(connection,user,key,target)
            restored = workflows.commit(connection,user,key,fields.get("revision"),snapshot,"restored")
            restored["references"] = workflows.reference_names(connection,key,restored["snapshot"]["graph"]["references"])
            return self.editor_json(restored)
        if action=="save":
            return self.editor_json(workflows.commit(connection,user,key,fields.get("revision"),
                                                     fields.get("snapshot"),fields.get("source") if fields.get("source") in (
                                                         "rules","model") else "saved"))
        raise accounts.RuleError("工作流操作不存在。",404)

    @staticmethod
    def mask_source(connection, user, artwork_id, size):
        _, byte_data = artifacts.original_bytes(connection, user["id"], artwork_id)
        image, _ = local_edits.source_image(byte_data,size)
        return Response(content=local_edits.png(image),media_type="image/png")

    def mask_job_page(self, connection, user, row, action):
        if action == "status":
            return self.editor_json({"state": row["state"]})
        if action == "source":
            return self.mask_source(connection,user,row["parent_artwork_id"],tuple(map(int,row["size"].split("x"))))
        if action == "mask":
            mask = connection.execute("SELECT mask_png FROM local_image_edits WHERE batch_id=?", (row["batch_id"],)).fetchone()
            return Response(content=mask[0],media_type="image/png")
        if action == "rejected":
            rejected = connection.execute("SELECT rejected_image,rejected_media FROM local_image_edits WHERE batch_id=?",
                                          (row["batch_id"],)).fetchone()
            if rejected[0] is not None:
                return Response(content=rejected[0],media_type=rejected[1])
        if action is None:
            rejected = connection.execute("SELECT rejected_image IS NOT NULL FROM local_image_edits WHERE batch_id=?",
                                          (row["batch_id"],)).fetchone()[0]
            return Response(content=local_edit_views.page(user,job=row,rejected=rejected))
        raise accounts.RuleError("这份局部改图记录没有所选内容。",404)

    @staticmethod
    def number(value):
        if not re.fullmatch(r"[1-9][0-9]{0,17}", value):
            raise accounts.RuleError("项目或素材编号无效。")
        return int(value)

    def submit_project(self, connection, user, path, route, fields):
        action = fields.get("action")
        if route is None:
            if action != "create":
                raise accounts.RuleError("项目操作无效。")
            project_id = projects.create_project(connection, user, fields.get("title", ""), fields.get("background", ""))
            if fields.get("industry"):
                self.select_industry(connection,user,project_id,fields["industry"])
            return redirect(f"{PROJECTS}{project_id}/?notice=created")
        project_id = int(route[1])
        base = f"{PROJECTS}{project_id}/"
        if path == base:
            if action=="industry":
                self.select_industry(connection,user,project_id,fields.get("industry",""))
                return redirect(base+"?notice=industry")
            if action=="install-flow":
                raw=fields.get("position","")
                if not re.fullmatch(r"[0-9]",raw):
                    raise accounts.RuleError("行业流程序号无效。")
                key=industry_packs.install(connection,user,project_id,int(raw),fields.get("version",""))
                return redirect(f"{WORKFLOWS}{key}/")
            if action == "update":
                projects.update_project(connection, user, project_id, self.number(fields.get("revision", "")),
                                        fields.get("title", ""), fields.get("background", ""))
                return redirect(base + "?notice=saved")
            if action in ("select", "new_canvas"):
                projects.select_project(connection, user, project_id)
                return redirect("/workspace/canvas/" if action == "new_canvas" else base)
            if action in ("trash", "restore"):
                projects.set_project_trash(connection, user, project_id, action == "trash")
                return redirect(PROJECTS + "?notice=trashed" if action == "trash" else base + "?notice=restored")
        if path == base + "assets/":
            projects.get_project(connection, user, project_id)
            title = fields.get("title", "")
            description = fields.get("description", "")
            if action == "image":
                filename, payload = fields.get("image", ("", b""))
                image = (payload, *projects.decode_reference(payload))
                projects.add_asset(connection, user, project_id, "image", title.strip() or filename, description, image)
                return redirect(base + "?notice=material#materials")
            if action == "text":
                projects.add_asset(connection, user, project_id, "text", title, description)
                return redirect(base + "?notice=material#materials")
        if route[2] and not route[3] and action in ("enable", "disable", "trash", "restore"):
            projects.change_asset(connection, user, project_id, int(route[2]), action)
            if action == "restore":
                return redirect(PROJECTS + "trash/?notice=restored")
            return redirect(base + "?notice=changed#materials")
        raise accounts.RuleError("项目或素材操作无效。")

    @staticmethod
    def select_industry(db,user,project,value):
        if not value:
            industry_packs.select(db,user,project,"")
            return
        pair=re.fullmatch(r"(ecommerce|marketing|ads|design|[a-f0-9]{32}):([1-9][0-9]{0,8})",value)
        if not pair:
            raise accounts.RuleError("请选择有效的行业能力包版本。")
        industry_packs.select(db,user,project,*pair.groups())

    def project_page(self, connection, user, project_id, message="", status=200, fields=None):
        project = projects.get_project(connection, user, project_id)
        selected = projects.current_project(connection, user)
        assets = projects.list_assets(connection, user, project_id)
        canvases = accounts.list_sketches(connection, user, project_id)
        return Response(status, project_views.project_page(
            user, project, selected, assets, canvases, message, status != 200, fields,
            canvas_editor.recent(connection,user,project_id),
            industry_packs.list_packs(connection,True),industry_packs.current(connection,project_id),
        ))

    def project_trash(self, connection, user, message="", status=200):
        return Response(status, project_views.recycle_bin(
            user, projects.list_projects(connection, user, trashed=True), projects.trashed_assets(connection, user),
            message, status != 200,
        ))

    def generation_chunks(self, connection, user, project_id):
        return {
            "feed": generation_views.timeline(user, generation_views.query_timeline(connection, user, project_id),
                                               chat_plans.list_for_project(connection, user, project_id)),
            "results": generation_views.results(user, generation_views.query_results(connection, user, project_id)),
        }

    def chat_plan_page(self, connection, user, plan, *, edit=False, notice="", error="", status=200, fields=None):
        project = projects.get_project(connection, user, plan["project_id"])
        rows = (generation_views.query_results(connection, user, project["id"], batch_id=plan["batch_id"])
                if plan["state"] == "executed" else ())
        changed = (plan["state"] in ("clarifying", "review") and chat_plans.context_changed(connection, user, plan))
        return Response(status, chat_plan_views.page(user, project, plan, edit=edit, changed=changed, rows=rows,
                                                     notice=notice, error=error, fields=fields))

    def image_chat(self, connection, user, project_id="", message="", status=200, fields=None, base_id="",canvas_id=""):
        project = (projects.get_project(connection, user, self.number(project_id)) if project_id
                   else projects.current_project(connection, user))
        chunks = self.generation_chunks(connection, user, project["id"]) if project else None
        base = artifacts.metadata(connection,user,base_id) if base_id else None
        if base and (not project or base["project_id"]!=project["id"]):
            raise accounts.RuleError("权限不足。原图须属于当前项目。",403)
        if canvas_id and project:
            artifacts.validate_canvas(connection,user,project["id"],canvas_id)
        elif base:
            canvas_id=base["canvas_id"]
        elif project:
            recent=canvas_editor.recent(connection,user,project["id"])
            canvas_id=recent["id"] if recent else ""
        return Response(status, generation_views.chat_page(
            user, project, generation.settings(connection), chunks, message, fields, base,canvas_id,
        ))

    def sketch_page(self, connection, user, sketch, message="", status=200):
        rows = generation_views.query_results(connection,user,sketch["project_id"],sketch["id"])
        generated = generation_views.results(user,rows,"canvas") if rows else ""
        other = [row for row in artifacts.search(connection,user,sketch["project_id"],sketch["id"])
                 if row["origin"] in ("upload","export")]
        archived = artifact_views.cards(user,other,back="canvas") if other else ""
        return Response(status, views.sketch_detail(
            user, sketch, projects.list_projects(connection, user), message, status != 200, generated, archived,
        ))

    def artwork_filters(self, query, project_id):
        page = query.get("page",["1"])[0]
        return {
            "project":project_id, "canvas":query.get("canvas",[""])[0],
            "q":query.get("q",[""])[0].strip()[:500],
            "sort":"old" if query.get("sort")==["old"] else "new",
            "layout":"images" if query.get("layout")==["images"] else "versions",
            "page":max(1,int(page)) if re.fullmatch(r"[0-9]{1,6}",page) else 1,
        }

    def artwork_project(self, connection, user, query):
        project_id = query.get("project",[""])[0]
        return (projects.get_project(connection,user,self.number(project_id)) if project_id
                else projects.current_project(connection,user))

    def artwork_gallery(self, connection, user, query, message="", status=200):
        project = self.artwork_project(connection,user,query)
        filters, canvases, rows, pending = {},(),(),0
        if project:
            filters = self.artwork_filters(query,project["id"])
            if filters["canvas"]:
                artifacts.validate_canvas(connection,user,project["id"],filters["canvas"])
            canvases = accounts.list_sketches(connection,user,project["id"]).fetchall()
            rows = artifacts.search(connection,user,project["id"],filters["canvas"],filters["q"],filters["sort"])
            pending = artifacts.pending_count(connection,user,project["id"])
        if query.get("notice")==["removed"]:
            message = "产物已移入回收站。"
        return Response(status,artifact_views.gallery(user,project,canvases,rows,filters,pending,message,status!=200))

    def artwork_trash(self, connection, user, query):
        project = self.artwork_project(connection,user,query)
        rows = artifacts.search(connection,user,project["id"],removed=True) if project else ()
        message = "产物已恢复，可以从项目产物或原画布打开。" if query.get("notice")==["restored"] else ""
        return Response(content=artifact_views.trash(user,project,rows,message))

    def artwork_preview(self, connection, user, image_id, query, message="", status=200):
        image = artifacts.metadata(connection,user,image_id)
        filters = self.artwork_filters(query,image["project_id"])
        if filters["canvas"]:
            artifacts.validate_canvas(connection,user,image["project_id"],filters["canvas"])
        rows = artifacts.search(connection,user,image["project_id"],filters["canvas"],filters["q"],filters["sort"])
        ids = [row["id"] for row in rows]
        position = ids.index(image_id) if image_id in ids else None
        neighbors = (ids[position-1] if position is not None and position>0 else None,
                     ids[position+1] if position is not None and position+1<len(ids) else None)
        versions = artifacts.family(connection,user,image)
        comparison = query.get("compare",[""])[0]
        if comparison and comparison not in {version["id"] for version in versions}:
            raise accounts.RuleError("权限不足。只能对比自己同一版本组中可用的产物。",403)
        compared = artifacts.metadata(connection,user,comparison) if comparison else None
        notes = {"uploaded":"作品已上传。","exported":"导出副本已保存，来源关系已记录。","text":"文字档案已保存。"}
        message = message or notes.get(query.get("notice",[""])[0],"")
        sources = canvas_editor.composite_sources(connection,user,image_id)
        return Response(status,artifact_views.preview(user,image,versions,filters,neighbors,compared,message,status!=200,
                                                     sources=sources))

    def submit_artwork(self, connection, user, image_id, action, fields):
        if action == "delete":
            row = artifacts.set_removed(connection,user,image_id,True)
            if fields.get("back") == "canvas":
                return redirect(f"{SKETCH_PREFIX}{row['canvas_id']}/")
            if fields.get("back") == "studio":
                return redirect(f"/workspace/?project={row['project_id']}")
            return redirect(f"{OUTPUTS}?project={row['project_id']}&notice=removed")
        if action == "restore":
            row = artifacts.set_removed(connection,user,image_id,False)
            return redirect(f"{ARCHIVE}trash/?project={row['project_id']}&notice=restored")
        if action == "text":
            artifacts.set_text(connection,user,image_id,fields.get("text",""),fields.get("revision",""))
            return redirect(f"{ARCHIVE}{image_id}/?notice=text")
        if action == "export":
            derivative = artifacts.export_png(connection,user,image_id)
            return redirect(f"{ARCHIVE}{derivative}/?notice=exported")
        raise accounts.RuleError("产物操作无效。",404)

    def form_error(self, connection, path, fields, user, error):
        if self.command == "POST" and user and path.startswith(learning.ROOT):
            if (route := LEARNING_LESSON.fullmatch(path)) and route[2] == "save/" and error.status in (400, 409):
                lesson = learning.require_lesson(user, route[1])
                values = learning.record(connection, user, lesson.key)
                field = fields.get("field")
                if self.headers.get("Accept") == "application/json":
                    payload = {"error": str(error)}
                    if error.status == 409 and field in values:
                        value, revision = values[field]
                        payload["current"] = {"value": value, "revision": revision}
                    return self.editor_json(payload, error.status)
                return Response(error.status, learning_views.detail(
                    user, lesson, values, learning.visible(user), error=str(error), edited=field,
                    submitted=fields.get("value", ""), submitted_revision=fields.get("revision", "")))
            if self.headers.get("Accept") == "application/json":
                return self.editor_json({"error": str(error)}, error.status)
        if user and user["role"]=="admin" and error.status in (400,409):
            if route:=INDUSTRY_ITEM.fullmatch(path):
                row=industry_packs.lookup(connection,route[1]) if route[1]!="new" else None
                history=industry_packs.history(connection,route[1]) if row else []
                return Response(error.status,industry_views.detail(user,row,history,error=str(error)))
            if (route:=EVAL_RUN.fullmatch(path)) and route[2] is None:
                data=evaluations.report(connection,user,route[1])
                return Response(error.status,evaluation_views.run_page(user,data,str(error)))
        if user and user["role"]=="admin" and error.status in (400,409):
            if route:=ADMIN_PROMPT.fullmatch(path):
                return self.admin_prompt(connection,user,route[1],error=str(error),status=error.status,fields=fields)
            if route:=ADMIN_WORKFLOW.fullmatch(path):
                return self.admin_workflow(connection,user,route[1],error=str(error),status=error.status)
        if user and (route:=APPROVAL.fullmatch(path)) and route[2]=="decide" and error.status!=403:
            return Response(error.status,workflow_views.approval_page(user,workflow_runs.approve_scope(connection,user,route[1]),str(error)))
        if path == "/setup/" and not user and error.status == 400:
            return Response(error.status, views.auth(True, str(error), error=True,
                            destination=fields.get("open", ""), request_id=fields.get("request_id", "")))
        if not user:
            return Response(error.status, views.auth(message=str(error), error=True))
        if path == IMAGES and user["role"] == "admin" and error.status != 403:
            return Response(error.status, generation_views.settings_page(
                user, generation.settings(connection), str(error), True, draft=fields,
            ))
        if path == WORKFLOW_TEXT and user["role"] == "admin" and error.status != 403:
            return Response(error.status,workflow_views.text_settings(
                user,workflow_drafts.settings(connection,public=True),str(error),True))
        if self.command == "POST" and (route := CHAT_PLAN.fullmatch(path)) and error.status != 403:
            plan = chat_plans.read(connection, user, route[1])
            return self.chat_plan_page(connection, user, plan, edit=route[2] == "save", error=str(error),
                                       status=error.status, fields=fields)
        if self.command == "POST" and path.startswith(CHAT) and error.status != 403:
            candidate = fields.get("project_id", "")
            return self.image_chat(connection, user, candidate if re.fullmatch(r"[1-9][0-9]{0,17}", candidate) else "",
                                   str(error), error.status, fields, fields.get("parent_id",""))
        if self.command == "POST" and path.startswith(ARCHIVE) and error.status != 403:
            if route := ARTWORK.fullmatch(path):
                return self.artwork_preview(connection,user,route[1],{},str(error),error.status)
            if path == ARCHIVE + "upload/":
                project_id = fields.get("project_id","")
                query = {"project":[project_id]} if re.fullmatch(r"[1-9][0-9]{0,17}",project_id) else {}
                return self.artwork_gallery(connection,user,query,str(error),error.status)
        if path == "/workspace/password/" and self.command == "POST":
            return Response(error.status, views.password(user, str(error), error=True))
        if path in ("/workspace/users/", "/workspace/users/status/") and user["role"] == "admin":
            rows = accounts.list_users(connection, user)
            return Response(error.status, views.users(user, rows, str(error), error=True,
                                                      username=fields.get("username", "")))
        if path == "/workspace/canvas/" and self.command == "POST" and error.status != 403:
            raw_project = fields.get("project_id", "")
            project = (projects.get_project(connection, user, int(raw_project))
                       if re.fullmatch(r"[1-9][0-9]{0,17}", raw_project) else projects.current_project(connection, user))
            rows = accounts.list_sketches(connection, user, project["id"]) if project else ()
            return Response(error.status, views.sketches(user, path, project, rows, str(error),
                                                         fields.get("request_id"), fields.get("title", ""),
                                                         fields.get("stroke", "")))
        if self.command == "POST" and error.status != 403:
            if path == PROJECTS:
                return Response(error.status, project_views.project_list(
                    user, projects.list_projects(connection, user), projects.current_project(connection, user),
                    str(error), True, fields,
                ))
            if route := PROJECT_ROUTE.fullmatch(path):
                if fields.get("action") == "restore":
                    return self.project_trash(connection, user, str(error), error.status)
                try:
                    return self.project_page(connection, user, int(route[1]), str(error), error.status, fields)
                except accounts.RuleError as denied:
                    return Response(denied.status, views.denied(user, str(denied), denied.status))
            if path.startswith(SKETCH_PREFIX):
                try:
                    sketch = accounts.get_sketch(connection, user, path.removeprefix(SKETCH_PREFIX).removesuffix("/"))
                except accounts.RuleError as denied:
                    return Response(denied.status, views.denied(user, str(denied), denied.status))
                return self.sketch_page(connection, user, sketch, str(error), error.status)
        return Response(error.status, views.denied(user, str(error), error.status))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--no-browser", action="store_true", help="Start without opening a browser.")
    actions.add_argument("--check-storage", action="store_true", help="Read and check the existing database.")
    options = parser.parse_args()

    try:
        if options.check_storage:
            check_storage()
            return 0
        with FrameServer((HOST, PORT), FrameHandler) as server:
            initialize_storage()
            image_worker.recover(connect)
            workflow_runs.recover(connect)
            evaluations.recover(connect)
            stopping = image_worker.start_worker(connect,recover_pending=False)
            workflow_runs.start_worker(connect,stopping)
            evaluations.start_worker(connect,stopping)
            print(f"FRAME is ready at {URL}\nPress Ctrl+C in this window to stop.", flush=True)
            if not options.no_browser:
                try:
                    webbrowser.open(URL)
                except webbrowser.Error:
                    print(f"Open {URL} manually.", flush=True)
            try:
                server.serve_forever()
            finally:
                stopping.set()
    except KeyboardInterrupt:
        print("\nFRAME stopped.")
    except (OSError, sqlite3.Error) as error:
        print(f"FRAME could not run: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
