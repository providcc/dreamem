import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_real_stdio(tmp_path):
    async def exercise():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "dreamem.mcp_server"],
            env={
                "USER_MEM_DIR": os.environ["USER_MEM_DIR"],
                "HOME": str(tmp_path),
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            },
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            info = await session.initialize()
            assert "umem_list" in info.instructions
            tools = {t.name: t for t in (await session.list_tools()).tools}
            assert set(tools) == {
                "umem_" + s
                for s in ("list", "read", "save", "delete", "search", "restore")
            }
            assert (
                len(tools["umem_save"].inputSchema["properties"]["type"]["enum"]) == 4
            )

            async def call(name, **kwargs):
                result = await session.call_tool("umem_" + name, kwargs)
                assert not result.isError, result.content
                return str(result.content)

            proposal = {
                "filename": "workflow_reports.md",
                "description": "reports",
                "type": "workflow",
                "entry_content": "默认导出格式为 CSV。",
                "scope": "财务",
                "exceptions": "旧账",
                "basis": "user",
            }
            await call("save", **proposal)
            compared = await call(
                "save",
                **(
                    proposal
                    | {"entry_content": "默认导出格式为 XLSX。", "preview": True}
                ),
            )
            assert "compare_values" in compared and "proposal" in compared
            assert "XLSX" not in await call("search", keyword="导出")
            loose = await session.call_tool(
                "umem_search",
                {"keyword": "输出 文件类型", "mode": "related", "max_bytes": 4096},
            )
            first = loose.structuredContent["result"][0]
            assert first["match"] == "related" and first["exceptions"] == "旧账"
            assert "guidance" in await call("list", focus="导出", guide=True)

            name = "profile_tools.md"
            await call(
                "save",
                filename=name,
                type="profile",
                description="tools",
                entry_content="Vim",
            )
            assert name in await call("list")
            hit = await session.call_tool("umem_search", {"keyword": "vim", "limit": 1})
            match = hit.structuredContent["result"][0]
            edit = {
                "filename": name,
                "description": "tools",
                "type": "profile",
                "entry_id": match["entry_id"],
                "expected_revision": match["revision"],
                "entry_content": "Vim",
                "basis": "verified",
                "evidence": "local test",
            }
            await call("save", **edit)
            assert "local test" in await call("list", focus="Vim")
            assert "issues" in await call("list", review=True)
            assert (await session.call_tool("umem_save", edit)).isError
            assert "hits: 1" in await call("read", filenames=[name])
            path = tmp_path / "memory" / name
            path.write_text(path.read_text().replace("pinned: false", "pinned: true"))
            result = await session.call_tool("umem_delete", {"filename": name})
            assert result.isError and "Pinned" in result.content[0].text
            path.write_text(path.read_text().replace("pinned: true", "pinned: false"))
            await call("delete", filename=name)
            assert "archive" in await call("search", keyword="vim")
            await call("restore", filename=name)
            assert "Vim" in await call("read", filenames=[name])
            await call(
                "save",
                filename=name,
                type="profile",
                description="tools",
                entry_content="oversized\n" * 95,
            )
            result = await session.call_tool("umem_restore", {"filename": name})
            assert result.isError and "Cannot restore" in result.content[0].text
            assert "oversized" not in await call("read", filenames=[name])

    asyncio.run(exercise())
