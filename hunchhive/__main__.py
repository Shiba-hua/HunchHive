"""The operator interface. All write operations are local and explicit."""
from __future__ import annotations
import argparse
import math
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

from . import __version__, community, controls, desktop, dispatch, external, forum, presentation, roles, selection
from .catalog import render_catalog, validate_card
from .engine import Hive, projects
from .precision import decimal, loads
from .resources import assess
from .store import dumps, require, schema


def _pairs(pairs):
    result = {}
    for key, val in pairs:
        require(key not in result, f"重复的 JSON 字段 {key}")
        result[key] = val
    return result


def read(path):
    text = sys.stdin.read() if str(path) == "-" else Path(path).read_text(encoding="utf-8")
    data = loads(text, object_pairs_hook=_pairs)
    dumps(data).encode()
    return data


def _plot_version():
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("matplotlib")
    except PackageNotFoundError:
        return None


def doctor():
    from . import runtime, workbench
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db = Hive(root/"work", create=True)
        db.verify()
        require(render_catalog([], root/"catalog").exists(), "目录导出异常")
        require(workbench.export_board(presentation.snapshot(db), root/"board").exists(), "工作台导出异常")
    return {"version": __version__, "local": "ok", "python": sys.version.split()[0],
            "sqlite": sqlite3.sqlite_version, "codex_on_path": bool(shutil.which("codex")),
            "default_backend":"desktop", "native_host":"check_in_desktop",
            "login": "not_checked", "model_access": "not_checked", "external": "opt-in",
            "matplotlib": _plot_version()}


def parser():
    app = argparse.ArgumentParser(prog="hh", description="在 Codex 中组织调查，追查线索，编排猜想。")
    app.add_argument("--version", action="version", version=__version__)
    app.add_argument("--home", type=Path, default=Path(".hunchhive"), help="本地工作区")
    commands = app.add_subparsers(dest="action", required=True)
    def cmd(name, about, args=""):
        p = commands.add_parser(name, help=about, description=about)
        for key in args.split():
            p.add_argument(key, type=int if key == "version" else str)
        return p
    cmd("doctor", "离线自检，不发送请求")
    cmd("init", "初始化或打开本地工作区")
    cmd("list", "委托与未完成工作")
    cmd("verify", "校验事件链与材料快照")
    cmd("new", "按委托和两项预算开始研究", "spec")
    commission=cmd("commission","建立共享调查并发表一号委托帖","spec")
    commission.add_argument("--directed-test", action="store_true", help="明确标记专门的工程测试")
    member=cmd("member","在当前原生子代理内访问研究社区","project")
    member.add_argument("key")
    member.add_argument("operation",choices=community.OPERATIONS)
    member.add_argument("reference",nargs="?")
    cmd("invite","协调者发出非强制邀请，正文由标准输入提供","project task")
    cmd("inbox","原协调会话读取自己的收件箱","project")
    cmd("screen","登记 AI 初筛建议及依据","project message spec")
    cmd("neutralize","登记本版独立评分的中性输入","project lead version spec")
    cmd("handover","原协调会话将同一项目交给指定的新会话，不转交私信","project thread")
    cmd("assess", "按未来验证预算检查替代方案，输入 JSON", "spec")
    cmd("roles", "列出各独立上下文的任务说明")
    cmd("check-card", "检查文章结构和引用编号", "file")
    render = cmd("render-history", "离线编排历史研究，禁止混入真实成果", "dest")
    render.add_argument("files", nargs="+")
    render.add_argument("--originals", type=Path, help="仅供本地阅读的论文图目录")
    cmd("slate", "并列比较影响、主观概率、新颖性与证据质量", "project")
    appraisal = cmd("appraise", "登记研究者本人的独立评价", "project lead version spec")
    appraisal.add_argument("--human", action="store_true")
    cmd("record-audit", "登记独立复查的筛选理由和对应任务", "project lead version spec")
    reply = cmd("adjudicate", "登记研究者对一条外审意见的核对", "project lead version review_id verdict reason")
    reply.add_argument("--human", action="store_true")
    view = cmd("show", "按编号恢复任务、材料、讨论或线索", "project")
    view.add_argument("key", nargs="?")
    view.add_argument("--history", action="store_true")
    view.add_argument("--packet", action="store_true", help="同时显示实际发送的材料")
    src = cmd("source", "登记材料及当前版本", "project spec file")
    src.add_argument("--view", type=Path)
    src.add_argument("--authorization", type=Path, help="新授权的独立凭据，仅在权利改变时使用")
    src.add_argument("--human", action="store_true", help="已获得研究者对此版本与用途的明确授权")
    src.add_argument("--masked", action="store_true", help="确认观察材料已去掉身份与结论")
    cmd("invalidate", "隔离失效材料，传播到引用它的结论", "project source status reason")
    cmd("share", "带出处共享一项公开材料", "project target source")
    job = cmd("run", "预览派工。--execute 默认仅预留 Desktop 工作，由原生宿主实际派出", "project spec")
    job.add_argument("--backend", choices=("desktop","cli"), default="desktop",
                      help="仅显式选择 cli 才允许启动 codex exec")
    job.add_argument("--execute", action="store_true")
    handoff = cmd("desktop", "原生宿主交接。仅从标准输入读取派工票与宿主回执", "project")
    handoff.add_argument("operation", choices=("launch","attach","poll","follow","sent","settle","abort","retire","pending"))
    handoff.add_argument("--confirmed-stopped",action="store_true")
    handoff.allow_abbrev = False
    cmd("propose", "登记线索和依据", "project spec")
    cmd("revise", "保留旧版并交新版本重新核查", "project lead version spec reason")
    for name in ("merge", "unmerge"):
        cmd(name, "归并或还原重复线索，保留两条记录", "project main other reason")
    threads = cmd("forum","按主题浏览共享讨论，指定帖子编号回看正文与评论","project")
    threads.add_argument("message",nargs="?")
    topic = cmd("topic","关闭或重开讨论，不改变研究结论","project message")
    topic.add_argument("operation",choices=("close","reopen"))
    topic.add_argument("reason")
    topic.add_argument("--human",action="store_true")
    note = cmd("post", "发布主帖或评论。只给 --task 时转发该任务的摘要原文", "project")
    note.add_argument("body",nargs="?")
    for opt in ("lead", "task", "reply", "title", "category", "kind"):
        note.add_argument("--" + opt)
    note.add_argument("--sources", nargs="+")
    note.add_argument("--human", action="store_true", help="研究者原话")
    vote = cmd("decide", "提名、采纳、搁置、否决、重开或确认发现", "project lead version decision reason")
    vote.add_argument("--human", action="store_true", help="记录已获得的研究者明确决定")
    cmd("pause", "停止派工，要求执行进程退出", "project")
    cmd("recover", "检查中断的本机任务，不重新调用", "project")
    cmd("resume", "核实无在途任务后继续工作", "project")
    cmd("close", "结束本次调查，保留所有档案", "project")
    cmd("reserve", "为研究者管理的实验预留额度，不启动作业", "project spec")
    cmd("release", "按已核实的释放记录结算", "project job hours receipt")
    preview = cmd("external-preview", "按当前线索生成单次外审预览，不发送", "project lead version provider")
    preview.add_argument("--manual", action="store_true", help="仅展示手动外审文本，不生成发送摘要")
    opt = cmd("external-review", "按本次明确批准送审，或导入人工取得的答复",
              "project lead version provider")
    opt.allow_abbrev = False
    opt.add_argument("file", nargs="?", help="仅导入时指定答复文件")
    mode = opt.add_mutually_exclusive_group(required=True)
    mode.add_argument("--approval-digest")
    mode.add_argument("--import-answer", action="store_true")
    opt.add_argument("--human", action="store_true", help="用户已明确批准本次预览所示的一次外发")
    opt.add_argument("--confirm-rights", action="store_true", help="已核实材料外发权限和脱敏")
    opt.add_argument("--actual-model")
    confirm = cmd("external-confirm", "核实中断外审的本地和服务端工作均已停止", "project task")
    confirm.allow_abbrev = False
    confirm.add_argument("--human", action="store_true", required=True)
    confirm.add_argument("--confirmed-stopped", action="store_true", required=True)
    export = cmd("export", "导出指定项目到新目录", "project dest")
    export.add_argument("--originals", type=Path, help="历史研究的本地论文图目录")
    export.add_argument("--history", nargs="+", metavar="FILE", help="把已核实的历史研究另列为回归测试")
    export.add_argument("--mode", choices=["catalog", "notes", "workbench"], default="catalog")
    board = cmd("board", "在本机开启只读工作台")
    board.add_argument("--port", type=int, default=0)
    return app


def execute(a):
    c = a.action
    if c == "doctor":
        return doctor()
    if c == "roles":
        return roles.RULES
    if c == "assess":
        spec = read(a.spec)
        schema(spec, "limits options")
        return assess(spec["limits"], spec["options"])
    if c == "check-card":
        validate_card(read(a.file))
        return {"status": "valid"}
    if c == "render-history":
        cards = [read(x) for x in a.files]
        require(all(x["status"] == "historical" for x in cards), "仅可输入历史研究重构")
        return {"index": str(render_catalog(cards, Path(a.dest), title="HunchHive", originals=a.originals))}
    store = Hive(a.home, create=c == "init")
    if c != "member":
        community.operator_access(store)
    if c in {"init", "verify"}:
        return store.verify()
    if c == "list":
        with store.transaction(False) as db:
            return [presentation.brief(p) for p in projects(db)]
    if c == "board":
        from .workbench import serve_board
        require(0 <= a.port <= 65535, "端口不合法")
        return serve_board(lambda: presentation.snapshot(store), port=a.port)
    if c == "new":
        spec = read(a.spec)
        schema(spec, "question budget validation")
        return store.new(**spec)
    if c == "commission":
        spec=read(a.spec)
        schema(spec,"question budget validation opening")
        require(isinstance(spec["opening"],dict),"请填写一号帖")
        return store.new(**spec,directed_test=a.directed_test)
    pid = a.project
    if c == "member":
        request=read("-") if a.operation in ("post","submit","send","reply") else a.reference
        return community.run(store,pid,a.key,a.operation,request)
    if c == "invite":
        return community.host(store,pid,a.task,sys.stdin.read())
    if c == "inbox":
        return community.host(store,pid)
    if c == "handover":
        return community.handover(store,pid,a.thread)
    if c in {"screen","neutralize"}:
        from . import screening
        if c=="screen":
            return screening.screen(store,pid,a.message,read(a.spec))
        return screening.neutralize(store,pid,a.lead,a.version,read(a.spec))
    if c == "slate":
        return selection.slate(store.get(pid))
    if c == "appraise":
        return selection.appraise(store, pid, a.lead, a.version, read(a.spec), human=a.human)
    if c == "record-audit":
        return selection.record_audit(store, pid, a.lead, a.version, read(a.spec))
    if c == "adjudicate":
        return selection.adjudicate(store, pid, a.lead, a.version, a.review_id,
                                    a.verdict, a.reason, human=a.human)
    if c == "show":
        return presentation.inspect(store, pid, a.key, history=a.history, packet=a.packet)
    if c == "source":
        return store.source(pid, read(a.spec), Path(a.file).read_bytes(),
                            view=a.view.read_bytes() if a.view else None, masked=a.masked,
                            authorization=a.authorization.read_bytes() if a.authorization else None, human=a.human)
    if c == "invalidate":
        return store.invalidate(pid, a.source, a.status, a.reason)
    if c == "share":
        return store.share(pid, a.target, a.source)
    if c == "run":
        spec = read(a.spec)
        if not a.execute:
            preview = desktop.preview if a.backend == "desktop" else dispatch.preview
            return [preview(store,pid,j) for j in spec] if isinstance(spec,list) else preview(store,pid,spec)
        submit = dispatch.batch if isinstance(spec,list) else dispatch.run
        result = submit(store,pid,spec,backend=a.backend)
        if a.backend == "desktop":
            return {"status":"reserved", "backend":"desktop", "tickets": result if isinstance(spec,list) else [result]}
        return result
    if c == "desktop":
        if a.operation == "pending":
            require(not a.confirmed_stopped, "仅退役可确认停止")
            return desktop.pending(store.get(pid))
        return desktop.handle(store,pid,a.operation,read("-"),confirmed_stopped=a.confirmed_stopped)
    if c == "propose":
        return store.propose(pid, read(a.spec))
    if c == "revise":
        return store.propose(pid, read(a.spec), lid=a.lead, version=a.version, reason=a.reason)
    if c in {"merge", "unmerge"}:
        return store.merge(pid, a.main, a.other, a.reason, undo=c == "unmerge")
    if c == "forum":
        return forum.browse(store.get(pid),a.message)
    if c == "topic":
        return forum.change(store,pid,a.message,a.operation,a.reason,human=a.human)
    if c == "post":
        return store.post(pid, a.body, lid=a.lead, task=a.task, sources=a.sources, reply=a.reply, human=a.human,
                          title=a.title, category=a.category, kind=a.kind)
    if c == "decide":
        return store.decide(pid, a.lead, a.version, a.decision, a.reason, human=a.human)
    if c in {"pause", "close"}:
        return store.pause(pid, finish=c == "close")
    if c == "recover":
        return dispatch.recover(store, pid)
    if c == "resume":
        return store.resume(pid)
    if c == "reserve":
        return controls.reserve(store, pid, read(a.spec))
    if c == "release":
        return controls.release(store, pid, a.job, decimal(a.hours), a.receipt)
    if c == "external-preview":
        return controls.preview(store, pid, a.lead, a.version, a.provider, manual=a.manual)
    if c == "external-confirm":
        return controls.confirm(store, pid, a.task, human=a.human, confirmed_stopped=a.confirmed_stopped)
    if c == "external-review":
        if a.import_answer:
            require(a.file and not a.human and not a.confirm_rights, "导入仅需答复文件和可选的实际模型")
            try:
                answer = Path(a.file).read_text(encoding="utf-8")
            except (OSError, ValueError):
                raise ValueError("无法读取外审答复") from None
            result = external.import_review(a.provider, answer, actual_model=a.actual_model)
            return controls.external_review(store, pid, a.lead, a.version, result)
        require(a.file is None and a.actual_model is None, "自动外审只接受本版预览，不能指定文件或实际模型")
        return controls.send(store, pid, a.lead, a.version, a.provider, approval=a.approval_digest,
                             human=a.human, confirm_rights=a.confirm_rights)
    if c == "export":
        history = [read(file) for file in (a.history or [])]
        return {"path": str(presentation.export(store, pid, Path(a.dest), a.mode, history=history, originals=a.originals))}
    raise ValueError("未知命令")


def main():
    app = parser()
    a = app.parse_args()
    try:
        result = execute(a)
        if result is not None:
            print(dumps(result))
        if a.action in ("run", "external-review"):
            replies = result if isinstance(result, list) else [result]
            if any(r.get("status", "complete") not in ("complete", "reserved") for r in replies):
                return 1
    except (ValueError, OSError, TypeError, KeyError, sqlite3.Error, OverflowError, RecursionError) as e:
        print(dumps({"error": str(e)}), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
