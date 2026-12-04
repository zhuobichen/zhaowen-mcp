"""数学建模 · 数据分析题 MCP 工具集的统一入口。

原来的 `run` / `resume` 命令随编排层（workflow / pipeline / agents）一起退役——
这个项目不再自己跑流程，而是把能力暴露成 MCP 工具，由 Agent 决定怎么用。

    python main.py mcp      启动 MCP server（stdio，给 Agent 用）
    python main.py serve    启动 HTTP 服务（给前端用，只含任务状态查询）

两者共用 `app/` 下的同一批逻辑：
`app/audit/` 是 MCP 工具，`app/utils`、`app/tools/` 是被它们复用的底层能力。
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))


def cmd_mcp() -> None:
    """启动 MCP server（stdio）。"""
    from app.audit.server import main as run_mcp

    run_mcp()


def cmd_serve(host: str, port: int) -> None:
    """启动 FastAPI。"""
    import uvicorn

    uvicorn.run("app.server:app", host=host, port=port)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="数学建模数据分析工具集",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    python main.py mcp
    python main.py serve --port 8000
        """,
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("mcp", help="启动 MCP server（stdio）")

    serve = sub.add_parser("serve", help="启动 HTTP 服务（给前端）")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()

    if args.command == "mcp":
        cmd_mcp()
    elif args.command == "serve":
        cmd_serve(args.host, args.port)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
