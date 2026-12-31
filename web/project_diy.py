"""Remote DIY projects and local, cancellable Codex jobs."""

import datetime as dt
import hashlib
import http.client
import json
import logging
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import diy_agent
import diy_bundle
import remote_db

_lock = threading.RLock()
_jobs = {}
_ready = False
_inventory_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="diy-list")


def schema():
    global _ready
    with _lock:
        if not _ready:
            with remote_db.connect() as db:
                db.execute("""CREATE TABLE IF NOT EXISTS app_diy_projects(
                    id uuid PRIMARY KEY, body jsonb NOT NULL, site bytea,
                    updated_at timestamptz NOT NULL DEFAULT now())""")
            _ready = True


def insert(p, site=None):
    schema()
    p.update(revision=1, task="", progress="", error="")
    with remote_db.connect() as db:
        db.execute(
            "INSERT INTO app_diy_projects(id,body,site) VALUES (%s,%s::jsonb,%s)",
            (p["id"], json.dumps(p), site),
        )


def _read(key, full=False):
    with remote_db.connect() as db:
        row = db.execute(
            "SELECT body,"
            + ("site" if full else "null")
            + " FROM app_diy_projects WHERE id=%s",
            (key,),
        ).fetchone()
    if not row:
        raise ValueError("没有找到该项目。")
    diy_agent.refresh_matches(row[0])
    return row


def _save(p, site=None, clear=False):
    revision = p["revision"]
    snapshot = dict(p, revision=revision + 1)
    with remote_db.connect() as db:
        if not db.execute(
            """UPDATE app_diy_projects SET body=%s::jsonb,
                site=CASE WHEN %s THEN NULL ELSE coalesce(%s,site) END,updated_at=now()
                WHERE id=%s AND body->>'revision'=%s""",
            (json.dumps(snapshot), clear, site, p["id"], str(revision)),
        ).rowcount:
            raise ValueError("项目已更新，请刷新后再试。")
    p["revision"] = revision + 1


def _public(p):
    return {
        k: v
        for k, v in p.items()
        if k not in ("notices", "selected", "baseFiles", "basePlan")
    }


def _inventory(host):
    import diy_deploy

    try:
        return {"host": host, "services": diy_deploy.inventory(host), "error": ""}
    except ValueError as exc:
        return {"host": host, "services": [], "error": str(exc)[:160]}
    except Exception:
        logging.getLogger(__name__).exception("DIY inventory unavailable on %s", host)
        return {"host": host, "services": [], "error": "远程服务列表暂不可用。"}


def _services(host):
    import diy_hosts

    if host not in ("all", *diy_hosts.HOSTS):
        raise ValueError("请选择支持的服务器。")
    hosts = diy_hosts.HOSTS if host == "all" else (host,)
    nodes = list(_inventory_pool.map(_inventory, hosts))
    items = [item for node in nodes for item in node["services"]]
    if items:
        with remote_db.connect() as db:
            titles = dict(
                db.execute(
                    "SELECT id::text,body->>'title' FROM app_diy_projects WHERE id=ANY(%s::uuid[])",
                    (list({item["id"] for item in items}),),
                ).fetchall()
            )
        for item in items:
            key = item["id"]
            item.update(
                title=titles.get(key) or "DIY · " + key[:8], linked=key in titles
            )
    return {"nodes": nodes}


def _manage(key, args):
    """Serialize with project jobs. SSH is never run under the global lock or a DB transaction."""
    import diy_deploy
    import diy_hosts

    host, operation, digest = (
        args.get("host"),
        args.get("operation"),
        args.get("digest"),
    )
    if (
        host not in diy_hosts.HOSTS
        or operation not in ("stop", "uninstall")
        or not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest)
    ):
        raise ValueError("请刷新远程服务列表，重新选择实例。")
    with _lock:
        if key in _jobs:
            raise ValueError("该项目正在处理其他操作，请稍后重试。")
        _jobs[key] = threading.Event()
    try:
        if operation == "stop":
            diy_deploy.stop(key, host, digest)
        else:
            diy_deploy.uninstall(key, digest, host)
        # A prior version can still be installed on another host. Only unlink
        # the active deployment if host AND version match the remote target.
        with remote_db.connect() as db:
            db.execute(
                """UPDATE app_diy_projects
                SET body=(body - 'deployment' - 'apiToken') || jsonb_build_object(
                    'revision',(body->>'revision')::int + 1,'error','','task','','progress',''),
                    updated_at=now()
                WHERE id=%s AND body #>> '{deployment,host}'=%s
                AND body #>> '{deployment,digest}'=%s""",
                (key, host, digest),
            )
        return {"ok": True}
    finally:
        with _lock:
            _jobs.pop(key, None)


def _remote(p, action, host, progress, stop):
    import diy_deploy
    import diy_hosts

    key = p["id"]
    kind = p.get("kind", "web")
    if action in ("probe", "deploy"):
        p["resources"] = diy_hosts.recommend(host, kind=kind)
        if action == "probe":
            return
        target = p["resources"]["host"]
        if not target:
            raise ValueError("没有符合条件的服务器，请查看资源检测结果。")
        _, site = _read(key, True)
        if not site or hashlib.sha256(site).hexdigest() != p.get("digest"):
            raise ValueError("构建已变更，请重新组装。")
        progress("Codex · 正在提交部署请求 · " + target)
        diy_agent.request_release(p, target, stop)
        progress("正在部署到 " + target + " 并验证站点")
        result = diy_deploy.deploy(key, p["digest"], target, site, kind=kind)
        if kind == "api":
            p["apiToken"] = result.pop("apiToken")
        p["deployment"] = dict(result, verified=True)
    elif action == "publish":
        result = diy_deploy.publish(
            key, p["deployment"]["digest"], p["deployment"]["host"]
        )
        if kind == "api":
            p["apiToken"] = result.pop("apiToken")
        p["deployment"] = dict(result, verified=True)
    elif action == "verify":
        p["deployment"]["verified"] = False
        result = diy_deploy.verify(
            key, p["deployment"]["digest"], p["deployment"]["host"]
        )
        p["deployment"] = dict(result, verified=True)
    elif action in ("stop", "uninstall"):
        if action == "uninstall":
            diy_deploy.uninstall(
                key, p["deployment"]["digest"], p["deployment"]["host"]
            )
        else:
            diy_deploy.stop(key, p["deployment"]["host"], p["deployment"]["digest"])
        del p["deployment"]
        p.pop("apiToken", None)


def _test_api(p, resource):
    import diy_deploy

    dep = p.get("deployment", {})
    if p.get("kind") not in ("api", "fullstack") or not dep.get("url"):
        raise ValueError("请先部署后端 API。")
    if dep.get("digest") != p.get("digest"):
        raise ValueError("线上运行的是修改前的代码，请重新部署后测试。")
    if dt.datetime.fromisoformat(
        dep["expiresAt"].replace("Z", "+00:00")
    ) <= dt.datetime.now(dt.timezone.utc):
        raise ValueError("实例已到期。")
    if (
        not isinstance(resource, str)
        or not re.fullmatch("[a-z][a-z0-9_]{0,39}", resource)
        or not any(entry["name"] == resource for entry in p["apiSpec"]["resources"])
    ):
        raise ValueError("请选择当前项目中的资源。")
    ip, port = diy_deploy.endpoint(dep["host"], dep["url"])
    client = http.client.HTTPConnection(ip, port, timeout=6)
    try:
        client.request("GET", "/api/" + resource + "?limit=5")
        response = client.getresponse()
        if response.status != 200 or "application/json" not in response.getheader(
            "Content-Type", ""
        ):
            raise ValueError("远程接口未返回可用的 JSON。")
        return {
            "status": response.status,
            "body": json.loads(response.read(512 * 1024)),
        }
    except (OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
        raise ValueError("无法读取远程接口，请核对内网连接和实例状态。") from exc
    finally:
        client.close()


def _work(p, action, host, stop):
    site = None

    def progress(message):
        if stop.is_set():
            raise InterruptedError
        p["progress"] = message
        _save(p)

    try:
        if action == "analyse":
            diy_agent.analyse(p, stop, progress)
        elif action == "expand-modules":
            diy_agent.expand_modules(p, stop, progress)
        elif action == "expand":
            diy_agent.expand_options(p, host, stop, progress)
        elif action == "assemble":
            site = diy_agent.assemble(p, stop, progress)
        elif action == "improve":
            updated, content = _edit(p, host, stop, progress)
            if stop.is_set():
                raise InterruptedError
            updated["revision"] = p["revision"]
            p, site = updated, content
        else:
            _remote(p, action, host, progress, stop)
    except InterruptedError:
        p["error"] = "操作已取消。"
    except ValueError as exc:
        p["error"] = str(exc)[:180]
    except Exception:
        logging.getLogger(__name__).exception("DIY job failed: %s", action)
        p["error"] = (
            "操作已取消。"
            if stop.is_set()
            else "Codex 暂时无法完成本次生成，请重试。"
            if action in ("analyse", "assemble", "expand", "expand-modules", "improve")
            else "服务器操作未完成，请检查连接后重试。"
        )
    finally:
        with _lock:
            try:
                p.update(task="", progress="")
                _save(p, site)
            finally:
                _jobs.pop(p["id"], None)


_TASKS = {
    "improve": "Trending Agent · 正在修改当前项目",
    "expand": "Trending Agent · 寻找更多成熟开源组件",
    "expand-modules": "Trending Agent · 根据已匹配项目寻找更多需求模块",
    "analyse": "Trending Agent · 拆解技术与功能",
    "assemble": "Codex 正在编写应用代码",
    "probe": "检测 CPU、内存与 /data 磁盘",
    "deploy": "评估服务器资源",
    "stop": "正在停止演示",
    "publish": "正在重新发布内网地址",
    "uninstall": "正在停止服务并清理远程部署目录",
    "verify": "正在校验远程站点",
}


def _launch(p, action, host="auto"):
    if len(_jobs) >= 4:
        raise ValueError("已有 4 个项目正在处理，请稍后重试。")
    p.update(task=action, progress=_TASKS[action], error="")
    _save(p)
    result = _public(p)
    stop = _jobs[p["id"]] = threading.Event()
    threading.Thread(target=_work, args=(p, action, host, stop), daemon=True).start()
    return result


def _change(args):
    change = diy_agent._text(args.get("change"), 6001)
    if not 2 <= len(change) <= 6000:
        raise ValueError("请用 2 至 6000 字描述要应用的改动。")
    return {
        "change": change,
        "strategy": diy_agent._text(args.get("strategy"), 12),
        "fullstack": args.get("fullstack") is True,
        "planOnly": args.get("planOnly") is True,
        "research": args.get("research") is True,
    }


def _edit(p, request, stop, progress):
    """Work privately until both the edited sources and the new build pass checks."""
    updated = deepcopy(p)
    updated.setdefault("changes", []).append(request["change"])
    built = p["status"] == "built"
    if request.get("fullstack"):
        updated["kind"] = "fullstack"
    if built:
        updated.update(baseFiles=p["files"], basePlan=p["plan"])
    if request.get("strategy"):
        diy_agent.choose_strategy(updated, request["strategy"])
    elif (
        request.get("research")
        or request.get("planOnly")
        or not any((p.get("choices") or {}).values())
    ):
        progress("Trending Agent · 研究新增功能与组件")
        diy_agent.analyse(updated, stop, progress)
    if request.get("planOnly") and not built:
        return updated, None
    progress("Codex · 正在修改当前项目源码" if built else "Codex · 正在编写当前项目")
    site = diy_agent.assemble(updated, stop, progress)
    if (
        built
        and updated.get("digest") == p.get("digest")
        and updated["files"] == p["files"]
    ):
        raise ValueError("未生成有效改动，保留原有代码。")
    return updated, site


def change_from_chat(key, revision, args, turn):
    with _lock:
        p, _ = _read(key)
        if (
            p.get("lastEditTurn") == turn
            or p.get("task")
            or p.get("revision") != revision
        ):
            raise ValueError("当前项目已更新或有任务进行中，本次没有重复提交。")
        if p["status"] not in ("ready", "built"):
            raise ValueError("请等项目完成拆解后再修改。")
        p["lastEditTurn"] = turn
        _action(p, "improve", dict(args, revision=revision))
        return {
            "queued": True,
            "message": "已在当前项目启动修改，完成后页面会自动更新。未重新部署。",
        }


def _settings(args):
    import codex_bridge

    model, effort, speed = (
        args.get("model") or None,
        args.get("effort") or None,
        args.get("speed", "standard"),
    )
    if not all(x is None or isinstance(x, str) for x in (model, effort, speed)):
        raise ValueError("模型配置无效。")
    try:
        model, effort = codex_bridge._selection(
            codex_bridge.list_models(), model, effort, speed
        )
    except RuntimeError as exc:
        raise ValueError(
            "无法使用该模型、推理强度或速度，请刷新模型列表后重试。"
        ) from exc
    return {"model": model, "effort": effort, "speed": speed}


def _action(p, action, args):
    status = p["status"]
    if (
        action == "cancel"
        and p["task"] in ("assemble", "analyse", "expand", "expand-modules", "improve")
        and p["id"] in _jobs
    ):
        _jobs[p["id"]].set()
        return _public(p)
    if p["id"] in _jobs or p["revision"] != args.get("revision"):
        raise ValueError("项目正在更新，请刷新后再试。")
    if action == "improve" and status in ("built", "ready"):
        return _launch(p, "improve", _change(args))
    if status == "draft" and action == "analyse":
        return _launch(p, action)
    if status == "ready" and action == "expand-modules":
        return _launch(p, action)
    if status == "ready" and action == "expand":
        module = next(
            (m for m in p["modules"] if m["id"] == args.get("moduleId")), None
        )
        if not module:
            raise ValueError("请选择要扩展推荐的功能模块。")
        return _launch(p, action, module["id"])
    if status in ("ready", "built") and action == "fork":
        new = {
            k: p[k]
            for k in (
                "title",
                "brief",
                "modules",
                "stack",
                "choices",
                "plans",
                "strategy",
                "model",
                "effort",
                "online",
            )
        }
        for field in (
            "changes",
            "baseFiles",
            "basePlan",
            "kind",
            "speed",
            "matchVersion",
            "features",
        ):
            if field in p:
                new[field] = p[field]
        new.update(
            id=str(uuid.uuid4()), status="ready", title=p["title"][:52] + " · 副本"
        )
        insert(new)
        return _public(new)
    if status == "ready" and action in ("choose", "assemble"):
        if "strategy" in args:
            diy_agent.choose_strategy(p, args["strategy"])
        choices = args.get("choices", p["choices"])
        items = diy_agent.selected(p, choices)
        diy_agent.choose_features(p, items, args.get("features"))
        p["choices"] = choices
        p["strategy"] = next(
            (s["id"] for s in p.get("plans", []) if s["choices"] == choices), ""
        )
        if action == "assemble":
            if not items:
                raise ValueError("请至少选择一项。")
            return _launch(p, action)
        p.update(error="")
        _save(p)
        return _public(p)
    if status == "built":
        if action == "reset" and not p.get("deployment"):
            for key in (
                "resources",
                "files",
                "digest",
                "plan",
                "notices",
                "selected",
                "apiSpec",
                "apiToken",
            ):
                p.pop(key, None)
            p.update(status="ready", error="")
            _save(p, clear=True)
            return _public(p)
        if (
            action == "publish"
            and p.get("deployment")
            and not p["deployment"].get("url")
        ):
            return _launch(p, action)
        if action in ("verify", "stop", "uninstall") and p.get("deployment"):
            return _launch(p, action)
        if action == "probe" or (action == "deploy" and not p.get("deployment")):
            import diy_hosts

            host = args.get("host", "auto")
            if host not in ("auto", *diy_hosts.HOSTS):
                raise ValueError("请选择支持的目标服务器。")
            return _launch(p, action, host)
    raise ValueError("当前项目状态不支持该操作。")


def handle(action, args, post):
    schema()
    if post and action == "services":
        return _services(args.get("host", "all"))
    if not post and action == "list":
        import diy_hosts

        with remote_db.connect() as db:
            rows = db.execute("""SELECT id,body->>'title',body->>'status',updated_at
                    FROM app_diy_projects ORDER BY updated_at DESC""").fetchall()
        return {
            "hosts": list(diy_hosts.HOSTS),
            "projects": [
                {
                    "id": str(key),
                    "title": title,
                    "status": status,
                    "updatedAt": ts.isoformat(),
                }
                for key, title, status, ts in rows
            ],
        }
    if post and action == "start":
        brief = diy_agent._text(args.get("brief"), 4001)
        if args.get("kind", "auto") not in ("web", "api", "fullstack", "auto"):
            raise ValueError("项目类型无效。")
        if not 3 <= len(brief) <= 4000:
            raise ValueError("请用 3 到 4000 字描述项目。")
        p = {
            "id": str(uuid.uuid4()),
            "title": brief[:28],
            "brief": brief,
            "kind": args.get("kind", "auto"),
            "status": "draft",
            **_settings(args),
            "online": args.get("online") is True,
            "modules": [],
            "choices": {},
            "stack": [],
        }
        with _lock:
            insert(p)
            return _launch(p, "analyse")
    try:
        key = str(uuid.UUID(str(args.get("id"))))
    except ValueError:
        raise ValueError("项目编号无效。") from None
    if post and action == "manage":
        return _manage(key, args)
    if post and action == "configure":
        # Do not hold the shared project lock while waiting for the Codex catalogue.
        settings = _settings(args)
        with _lock:
            p, _ = _read(key)
            if key in _jobs or p["revision"] != args.get("revision"):
                raise ValueError("项目正在更新，请刷新后再试。")
            p.update(settings)
            _save(p)
            return _public(p)
    if post and action == "testapi":
        return _test_api(_read(key)[0], args.get("resource"))
    if not post and action == "remote":
        import diy_deploy

        p, _ = _read(key)
        if not p.get("deployment"):
            raise ValueError("请先部署站点。")
        site = diy_deploy.fetch_site(
            key, p["deployment"]["digest"], p["deployment"]["host"]
        )
        return {"html": site.decode()}
    if not post and action in ("preview", "bundle"):
        p, site = _read(key, True)
        if not site or hashlib.sha256(site).hexdigest() != p.get("digest"):
            raise ValueError("请重新组装应用。")
        if p.get("kind") == "fullstack":
            site = json.loads(site)["html"].encode()
        if action == "preview":
            if p.get("kind") == "api":
                raise ValueError("纯后端服务请打开接口文档。")
            return {
                "html": site.decode().replace(
                    "connect-src 'self'", "connect-src 'none'", 1
                )
            }
        return diy_bundle.build(
            dict(p, site="" if p.get("kind") == "api" else site.decode())
        )
    with _lock:
        p, _ = _read(key)
        if post:
            return _action(p, action, args)
        if action == "get":
            if p["task"] and key not in _jobs:
                p.update(
                    task="", progress="", error="服务已重启，上次操作未完成，请重试。"
                )
                _save(p)
            return _public(p)
    raise ValueError("不支持该操作。")
