import json
import sys


def app():
    # Start the hook watchdog before importing Typer, MCP, PyYAML or HTTP clients.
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
    def dream(force: bool = False, dry_run: bool = False):
        """Consolidate inbox signals. A preview may contact the configured LLM."""
        from .dream import dream as process

        report = process(force=force, dry_run=dry_run)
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
        from .hook import STATE
        from .store import safe_path

        store = Store()
        root = store.root
        tx = Changes(root, store.today)
        state = json.loads(tx.get(STATE) or "{}")
        typer.echo(
            json.dumps(
                {
                    "root": str(root),
                    "active": len(tx.catalog),
                    "archive": len(tx.names(True)),
                    "inbox": len(list(safe_path(root, ".inbox").glob("*.md"))),
                    "last_dream_at": state.get("last_dream_at"),
                    "last_result": state.get("last_result"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )

    @cli.command()
    def inspect(filename: str | None = typer.Argument(None), archive: bool = False):
        """Inspect the index or a topic without incrementing hits."""
        from .store import index_for, render

        store = Store()
        tx = Changes(store.root, store.today)
        typer.echo(
            render(tx.topic(filename, archive)) if filename else index_for(tx.catalog)
        )

    try:
        cli()
    except (ValueError, RuntimeError, OSError) as error:
        typer.echo(str(error), err=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    app()
