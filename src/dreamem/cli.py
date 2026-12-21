import json
import sys


def app():
    # Start the hook watchdog before importing Typer, MCP or PyYAML.
    if sys.argv[1:2] == ["hook"] and "--help" not in sys.argv[2:]:
        from .hook import main

        return main(sys.argv[2:])
    import typer

    from .store import Changes, Store

    cli = typer.Typer(
        help="Dreamem • shared Markdown user memory",
        no_args_is_help=True,
        pretty_exceptions_enable=False,
        add_completion=False,
    )

    @cli.command()
    def init():
        """Initialize the private Git store and rebuild its index."""
        store = Store()
        store.init()
        typer.echo(store.root)

    @cli.command()
    def mcp():
        """Run the six memory tools on stdio."""
        from .mcp_server import run

        run()

    @cli.command()
    def hook(event: str, client: str = typer.Option(...)):
        """Handle session-start, pre-compact or session-end. Always fail open."""
        from .hook import main

        main([event, "--client", client])

    @cli.command()
    def dream(force: bool = False, dry_run: bool = False, drain: bool = False):
        """Consolidate explicit preferences and archive cold topics locally."""
        from .dream import dream as process

        if not drain or dry_run:
            report = process(force=force, dry_run=dry_run)
        else:
            report = None
            batches = 0
            merged_changes: dict[str, list[str]] = {}
            merged_files: set[str] = set()
            reviews = []
            archived = 0
            consumed = 0
            for i in range(20):
                step = process(force=force or (i > 0), dry_run=False)
                if step is None:
                    break
                batches += 1
                archived += step["archived"]
                consumed += step["consumed"]
                merged_files.update(step["files"])
                if "review" in step:
                    reviews.append({"batch": batches, **step["review"]})
                for fname, reasons in step["changes"].items():
                    merged_changes.setdefault(fname, []).extend(reasons)
                if step["consumed"] < 25:
                    break
            if batches:
                report = {
                    **({"reviews": reviews} if reviews else {}),
                    "archived": archived,
                    "changes": merged_changes,
                    "consumed": consumed,
                    "files": sorted(merged_files),
                    "batches": batches,
                }
        if report is not None:
            typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
        elif dry_run:
            typer.echo("No eligible batch.")

    @cli.command()
    def attach(client: str = "all"):
        """Generate independent client plugins without editing host configuration."""
        from .installer import install

        install(client)

    @cli.command()
    def detach(client: str = "all"):
        """Remove only unchanged Dreamem plugin files."""
        from .installer import install

        install(client, remove=True)

    @cli.command()
    def status():
        """Report location, counts and last Dream result."""
        from .config import ERROR_LOG
        from .file_io import inbox_files
        from .hook import STATE
        from .pending import PENDING, load
        from .store import safe_path

        store = Store()
        root = store.root
        tx = Changes(root, store.today)
        try:
            state = json.loads(tx.get(STATE) or "{}")
            if not isinstance(state, dict):
                state = {}
        except ValueError:
            state = {}
        payload = {
            "root": str(root),
            "active": len(tx.catalog),
            "archive": len(tx.names(True)),
            "inbox": len(inbox_files(root)),
            "pending_reviews": len(load(tx.get(PENDING))),
            "last_dream_at": state.get("last_dream_at"),
            "last_result": state.get("last_result"),
        }
        err_path = safe_path(root, ERROR_LOG)
        if err_path.is_file() and not err_path.is_symlink():
            lines = [
                ln
                for ln in err_path.read_text(errors="replace").splitlines()
                if ln.strip()
            ]
            if lines:
                payload["recent_errors"] = lines[-5:]
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))

    @cli.command()
    def search(
        keyword: str,
        limit: int = 5,
        archive: bool = True,
        mode: str = "exact",
        alternatives: int = 2,
    ):
        """Find relevant passages and their sources in the memory notes."""
        results = Store().search(
            keyword, archive, limit=limit, mode=mode, alternatives=alternatives
        )
        typer.echo(json.dumps(results, ensure_ascii=False, indent=2))

    @cli.command()
    def review(focus: str | None = typer.Argument(None), guide: bool = False):
        """Find contradictions, duplicates, hypotheses and broken links without writing."""
        typer.echo(
            json.dumps(Store().review(focus, guide=guide), ensure_ascii=False, indent=2)
        )

    @cli.command()
    def dismiss(review_id: str):
        """Keep current notes and close this exact incoming review after verification."""
        Store().dismiss(review_id)

    @cli.command()
    def replay(
        keyword: str,
        client: str | None = None,
        transcript: str | None = None,
        limit: int = 5,
        tools: bool = False,
        cite: str | None = None,
        expected_revision: str | None = None,
    ):
        """Search locally. Use --tools for tool outputs, --cite filename#id to attach a unique source."""
        from .replay import replay as lookup

        results = lookup(
            Store().root,
            keyword,
            client,
            transcript,
            limit,
            tools=tools,
            cite=cite,
            expected_revision=expected_revision,
        )
        typer.echo(json.dumps(results, ensure_ascii=False, indent=2))

    @cli.command()
    def inspect(filename: str | None = typer.Argument(None), archive: bool = False):
        """Inspect the index or a topic without incrementing hits."""
        from . import pending
        from .store import index_for, render

        store = Store()
        tx = Changes(store.root, store.today)
        typer.echo(
            render(tx.topic(filename, archive))
            if filename
            else index_for(tx.catalog, len(pending.load(tx.get(pending.PENDING))))
        )

    try:
        cli()
    except (ValueError, RuntimeError, OSError) as error:
        typer.echo(str(error), err=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    app()
