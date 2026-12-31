"""Command-line interface for crier."""

import os
import random
from datetime import datetime
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from . import __version__
from .config import (
    add_content_path,
    get_all_profiles,
    get_api_key,
    get_content_paths,
    get_llm_config,
    get_llm_retry_count,
    get_llm_truncate_fallback,
    get_platform_mode,
    get_profile,
    is_import_mode_key,
    is_llm_configured,
    is_manual_mode_key,
    is_platform_configured,
    is_short_form_platform,
    load_config,
    load_global_config,
    remove_content_path,
    set_api_key,
    set_content_paths,
    set_llm_config,
    set_profile,
)
from .audit import AuditItem
from .converters import parse_markdown_file
from .converters.markdown import read_source
from .platforms import PLATFORMS, get_platform
from .registry import (
    find_tracked_article,
    get_all_articles,
    get_article,
    get_article_by_file,
    get_failures,
    get_platform_publications,
    get_recorded_address,
    get_registry_path,
    infer_section,
    is_published,
    record_failure,
    record_publication,
    remove_publication,
)
from .publishing import article_for_platform
from .rewrite import apply_rewrite
from .utils import (
    find_content_files as _find_content_files,
)
from .utils import (
    get_content_date as _get_content_date,
)
from .utils import (
    get_content_tags as _get_content_tags,
)
from .utils import (
    is_in_content_paths as _is_in_content_paths,
)
from .utils import (
    parse_date_filter as _parse_date_filter_impl,
)

console = Console()


def _plain(text: object) -> str:
    """Escape text that crier did not write. Rich would read its [brackets] as markup."""
    return escape(str(text))


_SEVERITY_LABELS = {
    "error": "[red]ERROR[/red]",
    "warning": "[yellow]WARNING[/yellow]",
    "info": "[blue]INFO[/blue]",
}

# Padded for aligned tabular output in the check command
_SEVERITY_LABELS_PADDED = {
    "error": "[red]ERROR  [/red]",
    "warning": "[yellow]WARNING[/yellow]",
    "info": "[blue]INFO   [/blue]",
}


def _severity_label(severity: str, padded: bool = False) -> str:
    """Return a Rich-formatted label for a check severity level."""
    labels = _SEVERITY_LABELS_PADDED if padded else _SEVERITY_LABELS
    return labels.get(severity, severity)


def _parse_date_filter(value: str) -> datetime:
    """Parse date filter, raising click.BadParameter on invalid input."""
    try:
        return _parse_date_filter_impl(value)
    except ValueError:
        raise click.BadParameter(
            f"Invalid date format: '{value}'\n\n"
            "Examples:\n"
            "  --since 1d         (1 day ago)\n"
            "  --since 1w         (1 week ago)\n"
            "  --since 1m         (1 month ago)\n"
            "  --since 1y         (1 year ago)\n"
            "  --since 2025-01-01 (absolute date)"
        )


def _filter_files_by_date(
    files: list,
    since_dt: datetime | None,
    until_dt: datetime | None,
    use_mtime: bool = False,
) -> list:
    """Filter files by date (frontmatter by default, or file mtime).

    When using frontmatter date (default), files without a date are excluded.
    When using mtime, all files have a date so none are excluded.
    """
    filtered = []
    for f in files:
        if use_mtime:
            content_date = datetime.fromtimestamp(Path(f).stat().st_mtime)
        else:
            content_date = _get_content_date(f)
            if content_date is None:
                continue  # skip dateless files when filtering by frontmatter
        # Make comparison timezone-naive if needed
        if content_date.tzinfo is not None:
            content_date = content_date.replace(tzinfo=None)
        if since_dt and content_date < since_dt:
            continue
        if until_dt and content_date > until_dt:
            continue
        filtered.append(f)
    return filtered



@click.group()
@click.version_option(version=__version__)
def cli():
    """Crier - Cross-post your content everywhere."""


@cli.command()
def init():
    """Initialize crier for your project.

    Sets up the registry, detects content directories, and helps
    configure platforms for cross-posting.
    """
    import questionary

    from .config import get_db_path
    from .registry import init_db

    console.print("\n[bold]Welcome to Crier![/bold]")
    console.print("Let's set up cross-posting for your project.\n")

    # Step 1: Initialize SQLite registry
    db_path = get_db_path()
    if db_path.exists():
        console.print(f"[green]✓[/green] Registry already exists: {db_path}")
    else:
        init_db()
        console.print(f"[green]✓[/green] Created registry: {db_path}")

    console.print()

    # Step 2: Detect content directories
    console.print("[bold]Step 1: Content Directories[/bold]")
    console.print("[dim]Where are your markdown posts?[/dim]\n")

    # Look for common content directory patterns
    candidates = []
    for pattern in ["content", "posts", "articles", "blog", "_posts", "src/content"]:
        path = Path.cwd() / pattern
        if path.is_dir():
            # Count markdown files
            md_files = list(path.glob("**/*.md"))
            if md_files:
                candidates.append((str(path.relative_to(Path.cwd())), len(md_files)))

    current_paths = get_content_paths()
    if current_paths:
        console.print(f"[dim]Currently configured: {', '.join(current_paths)}[/dim]\n")

    if candidates:
        choices = [
            questionary.Choice(
                title=f"{path}/ ({count} markdown files)",
                value=path,
                checked=path in current_paths,
            )
            for path, count in candidates
        ]

        selected = questionary.checkbox(
            "Select directories to scan for content:",
            choices=choices,
        ).ask()

        if selected is None:
            console.print("[yellow]Setup cancelled.[/yellow]")
            return

        if selected:
            set_content_paths(selected)
            console.print(f"[green]✓[/green] Content paths: {', '.join(selected)}")

            # Set default exclude patterns for content discovery
            from .config import (
                DEFAULT_EXCLUDE_PATTERNS,
                DEFAULT_FILE_EXTENSIONS,
                set_exclude_patterns,
                set_file_extensions,
            )
            set_exclude_patterns(DEFAULT_EXCLUDE_PATTERNS)
            patterns_str = ', '.join(DEFAULT_EXCLUDE_PATTERNS)
            console.print(f"[green]✓[/green] Exclude patterns: {patterns_str}")

            # Set default file extensions
            set_file_extensions(DEFAULT_FILE_EXTENSIONS)
            console.print(f"[green]✓[/green] File extensions: {', '.join(DEFAULT_FILE_EXTENSIONS)}")
        else:
            console.print("[dim]No content paths selected. You can add them later with:[/dim]")
            console.print("[dim]  crier config content add <directory>[/dim]")
    else:
        console.print("[yellow]No content directories found.[/yellow]")
        console.print(
            "[dim]You can add them later with:"
            " crier config content add <directory>[/dim]"
        )

    console.print()

    # Step 3: Platform configuration
    console.print("[bold]Step 2: Platform Configuration[/bold]")
    console.print("[dim]Which platforms do you want to publish to?[/dim]\n")

    # Discovery is the single source of truth, including user adapters.
    choices = []
    for name, adapter in sorted(PLATFORMS.items()):
        is_configured = bool(get_api_key(name))
        status = " (configured)" if is_configured else ""
        choices.append(questionary.Choice(
            title=f"{name} — {adapter.description}{status}",
            value=name,
            checked=is_configured,
        ))

    selected_platforms = questionary.checkbox(
        "Select platforms to configure:",
        choices=choices,
    ).ask()

    if selected_platforms is None:
        console.print("[yellow]Setup cancelled.[/yellow]")
        return

    # Configure each selected platform
    for platform in selected_platforms:
        existing_key = get_api_key(platform)
        if existing_key:
            update = questionary.confirm(
                f"{platform} is already configured. Update API key?",
                default=False,
            ).ask()
            if not update:
                continue

        # Platform-specific prompts
        if platform == "bluesky":
            console.print(f"\n[bold]{platform}[/bold]")
            console.print(
                "[dim]Get an app password at:"
                " https://bsky.app/settings/app-passwords[/dim]"
            )
            handle = questionary.text("Bluesky handle (e.g., user.bsky.social):").ask()
            password = questionary.password("App password:").ask()
            if handle and password:
                set_api_key(platform, f"{handle}:{password}")
                console.print(f"[green]✓[/green] {platform} configured")
        elif platform == "mastodon":
            console.print(f"\n[bold]{platform}[/bold]")
            console.print("[dim]Create an access token in Preferences > Development[/dim]")
            instance = questionary.text("Instance URL (e.g., https://mastodon.social):").ask()
            token = questionary.password("Access token:").ask()
            if instance and token:
                set_api_key(platform, f"{instance}:{token}")
                console.print(f"[green]✓[/green] {platform} configured")
        elif platform == "devto":
            console.print(f"\n[bold]{platform}[/bold]")
            console.print("[dim]Get your API key at: https://dev.to/settings/extensions[/dim]")
            key = questionary.password("DEV.to API key:").ask()
            if key:
                set_api_key(platform, key)
                console.print(f"[green]✓[/green] {platform} configured")
        elif platform == "hashnode":
            console.print(f"\n[bold]{platform}[/bold]")
            console.print("[dim]Get your API key at: https://hashnode.com/settings/developer[/dim]")
            key = questionary.password("Hashnode API key:").ask()
            pub_id = questionary.text("Publication ID (from your publication settings):").ask()
            if key and pub_id:
                set_api_key(platform, f"{key}:{pub_id}")
                console.print(f"[green]✓[/green] {platform} configured")
        elif platform == "telegram":
            console.print(f"\n[bold]{platform}[/bold]")
            console.print("[dim]Get a bot token from @BotFather[/dim]")
            token = questionary.password("Bot token:").ask()
            chat_id = questionary.text("Chat ID (channel or group):").ask()
            if token and chat_id:
                set_api_key(platform, f"{token}:{chat_id}")
                console.print(f"[green]✓[/green] {platform} configured")
        elif platform == "discord":
            console.print(f"\n[bold]{platform}[/bold]")
            console.print("[dim]Create a webhook in channel settings[/dim]")
            webhook = questionary.password("Webhook URL:").ask()
            if webhook:
                set_api_key(platform, webhook)
                console.print(f"[green]✓[/green] {platform} configured")
        else:
            # Generic API key prompt
            console.print(f"\n[bold]{platform}[/bold]")
            key = questionary.password(f"{platform} API key:").ask()
            if key:
                set_api_key(platform, key)
                console.print(f"[green]✓[/green] {platform} configured")

    console.print()

    # Step 4: LLM Configuration (for auto-rewrite)
    console.print("[bold]Step 4: LLM Configuration (Optional)[/bold]")
    console.print(
        "[dim]Auto-rewrite uses an LLM to generate"
        " short-form posts from your articles.[/dim]"
    )
    console.print()

    # Check if already configured
    llm_already_configured = is_llm_configured()
    llm_source = None
    if llm_already_configured:
        if os.environ.get("OPENAI_API_KEY"):
            llm_source = "environment variable"
        else:
            llm_source = "config file"
        console.print(f"[green]✓[/green] LLM already configured (source: {llm_source})")
        configure_llm = questionary.confirm(
            "Update LLM configuration?",
            default=False,
        ).ask()
    else:
        configure_llm = questionary.confirm(
            "Configure LLM for auto-rewrite?",
            default=False,
        ).ask()

    if configure_llm:
        console.print()
        console.print(
            "[dim]Tip: Set OPENAI_API_KEY env var and it"
            " just works (defaults to gpt-4o-mini)[/dim]"
        )
        console.print()

        provider_choice = questionary.select(
            "Which provider?",
            choices=[
                questionary.Choice("OpenAI (default)", value="openai"),
                questionary.Choice("Custom/Ollama (OpenAI-compatible)", value="custom"),
            ],
        ).ask()

        if provider_choice == "openai":
            key = questionary.password("OpenAI API key (or press Enter to skip):").ask()
            if key:
                set_llm_config(api_key=key)
                console.print("[green]✓[/green] OpenAI API key saved")
                console.print(
                    "[dim]Using default: base_url=api.openai.com,"
                    " model=gpt-4o-mini[/dim]"
                )
        elif provider_choice == "custom":
            base_url = questionary.text(
                "Base URL:",
                default="http://localhost:11434/v1",
            ).ask()
            model = questionary.text(
                "Model name:",
                default="llama3",
            ).ask()
            key = questionary.password("API key (press Enter if not needed):").ask()

            if base_url and model:
                set_llm_config(base_url=base_url, model=model, api_key=key or "")
                console.print("[green]✓[/green] LLM configured")

    console.print()

    # Step 5: Summary and next steps
    console.print("[bold]Setup Complete![/bold]\n")
    console.print("Next steps:")
    console.print("  1. Run [cyan]crier audit[/cyan] to see what can be published")
    console.print("  2. Run [cyan]crier publish <file> --to <platform>[/cyan] to publish content")
    console.print("  3. Run [cyan]crier doctor[/cyan] to verify your API keys work")
    console.print()

    # Mention Claude Code integration
    console.print("[dim]Using Claude Code? Install the crier skill with:[/dim]")
    console.print("[dim]  crier skill install[/dim]")
    console.print("[dim]Then just ask Claude to cross-post your content![/dim]")
    console.print()


@cli.command()
@click.argument("file", type=click.Path(exists=True))
@click.option("--to", "-t", "platform_args", multiple=True,
              help="Platform(s) to publish to (can specify multiple)")
@click.option("--profile", "-p", "profile_name",
              help="Use a predefined profile (group of platforms)")
@click.option("--draft", is_flag=True, help="Publish as draft")
@click.option("--dry-run", is_flag=True,
              help="Preview what would be published without actually publishing")
@click.option("--manual", is_flag=True,
              help="Use manual mode: generate content for copy-paste instead of API")
@click.option("--no-browser", is_flag=True,
              help="Don't auto-open browser in manual mode")
@click.option("--rewrite", "rewrite_content", default=None,
              help="Use custom content instead of article body (for short-form platforms)")
@click.option("--rewrite-file", "rewrite_file", default=None, type=click.Path(exists=True),
              help="Read rewrite content from a file")
@click.option("--rewrite-author", "rewrite_author", default=None,
              help="Label for who wrote the rewrite (e.g., 'claude-code')")
@click.option("--auto-rewrite/--no-auto-rewrite", default=False,
              help="Auto-generate rewrites using configured LLM for short-form platforms")
@click.option("--auto-rewrite-retry", "-R", "auto_rewrite_retry", type=int, default=None,
              help="Retry auto-rewrite N times if output exceeds limit (default from config)")
@click.option("--auto-rewrite-truncate", "auto_rewrite_truncate", is_flag=True, default=None,
              help="Hard-truncate at sentence boundary if retries fail")
@click.option("--temperature", type=float, default=None,
              help="LLM temperature (0.0-2.0, higher=more creative)")
@click.option("--model", "model_override", default=None,
              help="Override LLM model for this publish")
@click.option("--yes", "-y", is_flag=True,
              help="Assume success for manual mode (skip confirmation prompt)")
@click.option("--json", "json_output", is_flag=True,
              help="Output results as JSON for automation")
@click.option("--batch", is_flag=True,
              help="Non-interactive batch mode"
                   " (implies --yes --json, skips manual/import platforms)")
@click.option("--quiet", "-q", is_flag=True,
              help="Suppress non-essential output (for scripting)")
@click.option("--schedule", "schedule_time", default=None,
              help="Schedule publish for later (e.g., 'tomorrow 9am', '2025-01-24 09:00')")
@click.option("--thread", is_flag=True,
              help="Split content into a thread for social platforms (Bluesky, Mastodon)")
@click.option("--thread-style", "thread_style", default="numbered",
              type=click.Choice(["numbered", "simple", "emoji"]),
              help="Thread numbering style (default: numbered)")
@click.option("--no-check", is_flag=True,
              help="Skip pre-publish validation checks")
@click.option("--strict", is_flag=True,
              help="Treat check warnings as errors (block publish)")
def publish(file: str, platform_args: tuple[str, ...], profile_name: str | None,
            draft: bool, dry_run: bool, manual: bool, no_browser: bool,
            rewrite_content: str | None, rewrite_file: str | None, rewrite_author: str | None,
            auto_rewrite: bool, auto_rewrite_retry: int | None, auto_rewrite_truncate: bool | None,
            temperature: float | None, model_override: str | None,
            yes: bool, json_output: bool, batch: bool, quiet: bool, schedule_time: str | None,
            thread: bool, thread_style: str, no_check: bool, strict: bool):
    """Publish a markdown file to one or more platforms.

    For short-form platforms (Bluesky, Twitter, etc.), use --rewrite to provide
    custom content that fits the platform's character limit.

    Use --auto-rewrite to automatically generate short-form content using
    a configured LLM (OpenAI, Ollama, etc.). Configure LLM in ~/.config/crier/config.yaml.

    Use --manual to generate content for copy-paste instead of using APIs.
    This is useful for platforms with restrictive API access (Medium, LinkedIn).

    Use --batch for non-interactive automation (implies --yes --json, skips manual platforms).
    """
    import json as json_module
    import webbrowser

    import pyperclip
    from rich.panel import Panel

    from .config import get_default_profile, get_rewrite_author

    # Batch mode implies --yes and --json
    if batch:
        yes = True
        json_output = True

    # Silent mode: suppress non-essential output
    silent = quiet or json_output

    # Validate --auto-rewrite requires LLM configuration
    llm_provider = None
    if auto_rewrite:
        if not is_llm_configured():
            if json_output:
                print(json_module.dumps({
                    "success": False,
                    "error": "--auto-rewrite requires LLM configuration",
                }))
            else:
                console.print("[red]Error: LLM not configured for --auto-rewrite[/red]")
                console.print()
                console.print("[bold]Fix:[/bold] export OPENAI_API_KEY=sk-...")
                console.print("[bold]Or:[/bold]  crier config llm set api_key sk-...")
                console.print()
                console.print(
                    "[dim]For Ollama: crier config llm set"
                    " base_url http://localhost:11434/v1[/dim]"
                )
                console.print("[dim]            crier config llm set model llama3[/dim]")
            raise SystemExit(1)

        # Resolve auto-rewrite settings from config if not specified on CLI
        if auto_rewrite_retry is None:
            auto_rewrite_retry = get_llm_retry_count()
        if auto_rewrite_truncate is None:
            auto_rewrite_truncate = get_llm_truncate_fallback()

        # Initialize LLM provider with optional overrides
        from .llm import get_provider
        llm_config = get_llm_config()
        llm_provider = get_provider(
            llm_config,
            temperature=temperature,
            model=model_override,
        )
        if not llm_provider:
            if json_output:
                print(json_module.dumps({
                    "success": False,
                    "error": "Failed to initialize LLM provider",
                }))
            else:
                console.print("[red]Error: Failed to initialize LLM provider.[/red]")
            raise SystemExit(1)

    # Resolve platforms from --to and --profile
    platforms: list[str] = []

    if profile_name:
        profile_platforms = get_profile(profile_name)
        if profile_platforms is None:
            if json_output:
                print(json_module.dumps({
                    "success": False,
                    "error": f"Unknown profile: {profile_name}",
                }))
            else:
                console.print(f"[red]Unknown profile: {_plain(profile_name)}[/red]")
                console.print(
                    "[dim]Create a profile with:"
                    " crier config profile set <name> <platforms>[/dim]"
                )
            raise SystemExit(1)
        platforms.extend(profile_platforms)

    if platform_args:
        platforms.extend(platform_args)

    # Use default_profile if no platforms specified
    if not platforms:
        default_profile = get_default_profile()
        if default_profile:
            profile_platforms = get_profile(default_profile)
            if profile_platforms:
                platforms.extend(profile_platforms)
                if not silent:
                    console.print(f"[dim]Using default profile: {_plain(default_profile)}[/dim]")

    # Require explicit platform selection
    if not platforms:
        if json_output:
            print(json_module.dumps({"success": False, "error": "No platform specified"}))
        else:
            console.print("[red]No platform specified.[/red]")
            console.print()

            # Show available profiles if any
            all_profiles = get_all_profiles()
            if all_profiles:
                console.print("[bold]Available profiles:[/bold]")
                for pname, plats in list(all_profiles.items())[:5]:  # Show up to 5
                    expanded = get_profile(pname)
                    platforms_str = ", ".join(expanded or plats)
                    console.print(f"  --profile {_plain(pname)}  [dim]({_plain(platforms_str)})[/dim]")
                if len(all_profiles) > 5:
                    console.print(f"  [dim]... and {len(all_profiles) - 5} more[/dim]")
                console.print()

            console.print("[bold]Or specify directly:[/bold]")
            console.print("  --to devto --to bluesky")
            console.print()
            console.print("[dim]Set a default: crier config set default_profile <name>[/dim]")
        raise SystemExit(1)

    # Preserve whether attribution was explicitly supplied before resolving UI defaults.
    explicit_rewrite_author = rewrite_author
    # Use config default for rewrite_author if not specified
    if rewrite_author is None:
        rewrite_author = get_rewrite_author()

    # Remove duplicates while preserving order
    seen = set()
    unique_platforms = []
    for p in platforms:
        if p not in seen:
            seen.add(p)
            unique_platforms.append(p)
    platforms = unique_platforms

    # Pre-publish validation checks
    if not no_check:
        from .checker import check_file, publish_notices
        from .config import get_check_overrides, get_site_base_url

        report = check_file(
            file,
            platforms=platforms,
            severity_overrides=get_check_overrides(),
            site_base_url=get_site_base_url(),
        )

        if strict:
            report = report.with_elevated_warnings()

        if report.results:
            if report.has_errors:
                if json_output:
                    print(json_module.dumps({
                        "success": False,
                        "error": "Pre-publish check failed",
                        "checks": [
                            {"severity": r.severity, "check": r.check_name, "message": r.message}
                            for r in report.results
                        ],
                    }))
                else:
                    console.print("\n[red]Pre-publish check failed:[/red]")
                    for r in report.results:
                        label = _severity_label(r.severity)
                        console.print(f"  {label} {r.check_name}: {_plain(r.message)}")
                    console.print("\n[dim]Use --no-check to skip validation.[/dim]")
                raise SystemExit(1)

            # Warnings present but no errors — show and continue
            if not silent:
                warning_count = sum(1 for r in report.results if r.severity == "warning")
                info_count = sum(1 for r in report.results if r.severity == "info")
                parts = []
                if warning_count:
                    parts.append(f"{warning_count} warning{'s' if warning_count != 1 else ''}")
                if info_count:
                    parts.append(f"{info_count} info")
                console.print(f"[dim]Pre-publish check: {', '.join(parts)}. Continuing...[/dim]")
                if not (rewrite_content or rewrite_file):
                    for notice in publish_notices(report):
                        console.print(f"  [yellow]•[/yellow] {_plain(notice)}")

    # Materialize --rewrite-file into rewrite_content before any branch
    # consumes it. The scheduling branch below returns early, so reading
    # the file later would silently drop the rewrite from scheduled posts.
    if rewrite_file:
        rewrite_content = read_source(rewrite_file).strip()

    # Handle scheduling if --schedule is provided
    if schedule_time:
        from .scheduler import create_scheduled_post, parse_schedule_time

        scheduled_dt = parse_schedule_time(schedule_time)
        if scheduled_dt is None:
            if json_output:
                print(json_module.dumps({
                    "success": False,
                    "error": f"Could not parse schedule time: {schedule_time}",
                }))
            else:
                console.print(f"[red]Could not parse schedule time: {_plain(schedule_time)}[/red]")
                console.print()
                console.print("Examples:")
                console.print("  --schedule '2025-01-24 09:00'")
                console.print("  --schedule 'tomorrow 9am'")
                console.print("  --schedule 'in 2 hours'")
            raise SystemExit(1)

        from .publishing import (
            PublishRequest,
            RewriteOptions,
            ThreadOptions,
            preview_rewrite,
        )

        problems = {
            platform_name: problem
            for platform_name in platforms
            if (problem := preview_rewrite(PublishRequest(
                Path(file), platform_name,
                rewrite=RewriteOptions(content=rewrite_content),
                thread=ThreadOptions(thread, thread_style),
            )))
        }

        # Preview without persisting when --dry-run is set
        if dry_run:
            local_time = scheduled_dt.astimezone()
            time_str = local_time.strftime('%Y-%m-%d %H:%M %Z')
            if json_output:
                output = {
                    "command": "publish",
                    "scheduled": True,
                    "dry_run": True,
                    "file": file,
                    "platforms": list(platforms),
                    "scheduled_time": scheduled_dt.isoformat(),
                    "rewrite": rewrite_content,
                    **({"problems": problems} if problems else {}),
                }
                print(json_module.dumps(output, indent=2, default=str))
            else:
                console.print(f"[bold]Dry Run[/bold] - would schedule for {time_str}")
                for platform_name in platforms:
                    console.print(f"  • {_plain(platform_name)}")
                if rewrite_content:
                    console.print(f"  [dim]rewrite: {len(rewrite_content)} chars[/dim]")
                _print_schedule_problems(problems)
            return

        # Create scheduled posts for each platform
        scheduled_posts = []
        for platform_name in platforms:
            post = create_scheduled_post(
                file_path=file,
                platform=platform_name,
                scheduled_time=scheduled_dt,
                rewrite=rewrite_content,
                auto_rewrite=auto_rewrite,
                profile=profile_name,
                rewrite_author=explicit_rewrite_author if auto_rewrite else rewrite_author,
                thread=thread,
                thread_style=thread_style,
                draft=draft,
                auto_rewrite_retry=auto_rewrite_retry,
                auto_rewrite_truncate=auto_rewrite_truncate,
                temperature=temperature,
                model=model_override,
            )
            scheduled_posts.append(post)

        if json_output:
            output = {
                "command": "publish",
                "scheduled": True,
                "file": file,
                "posts": [p.to_dict() for p in scheduled_posts],
                "scheduled_time": scheduled_dt.isoformat(),
                **({"problems": problems} if problems else {}),
            }
            print(json_module.dumps(output, indent=2, default=str))
        else:
            local_time = scheduled_dt.astimezone()
            time_str = local_time.strftime('%Y-%m-%d %H:%M %Z')
            console.print(f"[green]✓ Scheduled for {time_str}[/green]")
            for post in scheduled_posts:
                console.print(f"  • {_plain(post.platform)}: {post.id}")
            _print_schedule_problems(problems)
            console.print()
            console.print("[dim]Run 'crier schedule list' to view scheduled posts.[/dim]")
            console.print(
                "[dim]Run 'crier schedule run' to process"
                " due posts (add to crontab).[/dim]"
            )
        return

    # Batch mode: filter out manual/import platforms
    skipped_platforms = []
    if batch:
        api_platforms = []
        for p in platforms:
            mode = get_platform_mode(p)
            if mode == 'api':
                api_platforms.append(p)
            else:
                skipped_platforms.append({"platform": p, "reason": f"skipped ({mode} mode)"})
        platforms = api_platforms

        if not platforms:
            # All platforms were manual/import - output JSON and exit
            if json_output:
                output = {
                    "command": "publish",
                    "file": file,
                    "results": [],
                    "skipped": skipped_platforms,
                    "summary": {"succeeded": 0, "failed": 0, "skipped": len(skipped_platforms)},
                }
                print(json_module.dumps(output, indent=2))
            else:
                console.print("[yellow]No API platforms to publish to in batch mode.[/yellow]")
            return

    from dataclasses import replace
    source_article = parse_markdown_file(file)
    article = replace(source_article, tags=list(source_article.tags or []))

    if draft:
        article.published = False

    # Handle rewrite content (--rewrite-file was materialized into
    # rewrite_content before the scheduling branch above)
    is_rewritten = False
    posted_content = None
    if rewrite_content:
        is_rewritten = True
        posted_content = rewrite_content
        article = apply_rewrite(article, rewrite_content)

    # Require canonical_url for registry tracking
    if not article.canonical_url:
        console.print("[yellow]Warning: Missing canonical_url in front matter[/yellow]")
        console.print()
        console.print("[dim]Fix: Add to your file's YAML front matter:[/dim]")
        console.print("[dim]  canonical_url: https://yoursite.com/path/to/article/[/dim]")
        console.print()
        console.print("[dim]Or set site_base_url for auto-inference:[/dim]")
        console.print("[dim]  crier config set site_base_url https://yoursite.com[/dim]")
        console.print()

    # Warn if file is outside content_paths
    file_path = Path(file)
    if not _is_in_content_paths(file_path):
        content_paths = get_content_paths()
        if content_paths:
            console.print(
                "[yellow]Note: This file is not in your"
                " configured content_paths.[/yellow]"
            )
            console.print(
                "[dim]It will be tracked in the registry,"
                " but `crier audit` won't find it.[/dim]"
            )
            console.print(
                "[dim]To include it in audits, run:"
                " crier config content add <directory>[/dim]"
            )
            console.print()

    # Dry run: show what would be published
    if dry_run:
        console.print("\n[bold]Dry Run Preview[/bold]")
        console.print("[dim]No changes will be made[/dim]\n")

        info_table = Table(show_header=False, box=None)
        info_table.add_column("Field", style="cyan")
        info_table.add_column("Value")

        info_table.add_row("File", _plain(file))
        info_table.add_row("Title", _plain(article.title))
        info_table.add_row(
            "Description",
            _plain(article.description) if article.description else "[dim]not set[/dim]",
        )
        info_table.add_row(
            "Tags", _plain(", ".join(article.tags)) if article.tags else "[dim]none[/dim]"
        )
        info_table.add_row(
            "Canonical URL",
            _plain(article.canonical_url) if article.canonical_url else "[dim]not set[/dim]",
        )
        info_table.add_row("Status", "Draft" if not article.published else "Published")
        info_table.add_row("Body", f"{len(article.body)} characters")

        console.print(info_table)
        console.print()

        platform_table = Table(title="Target Platforms")
        platform_table.add_column("Platform", style="cyan")
        platform_table.add_column("Status", style="green")
        platform_table.add_column("Notes")

        # Track platforms needing auto-rewrite
        rewrite_previews = {}

        for platform_name in platforms:
            api_key = get_api_key(platform_name)
            if not api_key:
                # Get API key URL if available
                notes = f"crier config set {platform_name}.api_key YOUR_KEY"
                if platform_name in PLATFORMS:
                    platform_cls = PLATFORMS[platform_name]
                    api_url = getattr(platform_cls, 'api_key_url', None)
                    if api_url:
                        notes = f"Get key: {api_url}"
                platform_table.add_row(
                    _plain(platform_name),
                    "[red]✗ Not configured[/red]",
                    _plain(notes)
                )
            elif platform_name not in PLATFORMS:
                platform_table.add_row(
                    _plain(platform_name),
                    "[red]✗ Unknown[/red]",
                    "Platform not found"
                )
            else:
                platform_cls = get_platform(platform_name)
                platform = platform_cls(api_key or "dry-run")
                max_len = platform.max_content_length
                posted = article if is_rewritten else article_for_platform(article, platform)
                length = len(posted.body)
                if manual or is_manual_mode_key(api_key):
                    length = len(platform.format_for_manual(posted))
                elif is_rewritten:  # Count what is posted, including the link
                    length = platform.rewrite_length(posted)

                # Check if auto-rewrite would be triggered
                if (
                    auto_rewrite and llm_provider and not is_rewritten
                    and max_len and length > max_len
                ):
                    platform_table.add_row(
                        platform_name,
                        "[yellow]⚙ Needs rewrite[/yellow]",
                        f"Content too long ({length} > {max_len})"
                    )
                    max_len = platform.rewrite_max_length(article)
                    # Generate actual rewrite preview
                    try:
                        console.print(
                            f"[dim]Generating rewrite preview"
                            f" for {platform_name}...[/dim]"
                        )
                        from .llm import LLMProviderError
                        rewrite_result = llm_provider.rewrite(
                            title=article.title,
                            body=article.body,
                            max_chars=max_len,
                            platform=platform_name,
                        )
                        rewrite_previews[platform_name] = {
                            "text": rewrite_result.text,
                            "length": len(rewrite_result.text),
                            "max": max_len,
                            "fits": len(rewrite_result.text) <= max_len,
                        }
                    except LLMProviderError as e:
                        rewrite_previews[platform_name] = {"error": str(e)}
                elif thread and platform.supports_threads:
                    platform_table.add_row(
                        platform_name,
                        "[green]✓ Ready[/green]",
                        "Would publish as a thread if it needs more than one post"
                    )
                elif max_len and length > max_len:
                    advice = (
                        f"shorten the rewrite by {length - max_len}, link included"
                        if is_rewritten else "use --rewrite or --auto-rewrite"
                    )
                    platform_table.add_row(
                        platform_name,
                        "[red]✗ Content too long[/red]",
                        f"{length} > {max_len} chars ({advice})"
                    )
                else:
                    platform_table.add_row(
                        platform_name,
                        "[green]✓ Ready[/green]",
                        "Would publish"
                    )

        console.print(platform_table)

        # Show rewrite previews if any
        if rewrite_previews:
            console.print()
            console.print("[bold]Auto-Rewrite Previews[/bold]")
            for platform_name, preview in rewrite_previews.items():
                if "error" in preview:
                    console.print(f"\n[red]✗ {platform_name}: {_plain(preview['error'])}[/red]")
                else:
                    pct = preview['length'] * 100 // preview['max']
                    if preview["fits"]:
                        status = "[green]✓ Fits[/green]"
                    else:
                        status = "[red]✗ Still too long[/red]"
                    length = preview['length']
                    max_len = preview['max']
                    console.print(
                        f"\n[bold]{platform_name}[/bold]"
                        f" ({length}/{max_len} chars, {pct}%)"
                        f" {status}"
                    )
                    console.print(Panel(_plain(preview["text"]), border_style="dim"))

        return

    # Actual publishing with results table
    results = []

    for platform_name in platforms:
        api_key = get_api_key(platform_name)

        # Determine mode:
        # 1. Import mode: api_key is "import" - user imports from canonical URL
        # 2. Manual mode: --manual flag or api_key is "manual"/"paste" - copy-paste
        # 3. API mode: normal API publishing
        use_import = is_import_mode_key(api_key)
        use_manual = manual or is_manual_mode_key(api_key)

        # Check if platform is configured at all
        if not api_key and not is_platform_configured(platform_name):
            results.append({
                "platform": platform_name,
                "success": False,
                "error": "Not configured",
                "url": None,
                "id": None,
            })
            continue

        try:
            platform_cls = get_platform(platform_name)

            # For manual/import mode with no real API key, we still need a platform instance
            # Pass a dummy key since we won't be making API calls
            is_real_key = (
                api_key
                and not is_manual_mode_key(api_key)
                and not is_import_mode_key(api_key)
            )
            effective_key = api_key if is_real_key else "manual"
            platform = platform_cls(effective_key)

            # Handle import mode (api_key: import) - user imports from canonical URL
            if use_import:
                if not article.canonical_url:
                    results.append({
                        "platform": platform_name,
                        "success": False,
                        "error": "Import mode requires canonical_url in front matter",
                        "url": None,
                        "id": None,
                    })
                    continue

                # Platform-specific import URLs
                import_urls = {
                    "medium": "https://medium.com/p/import",
                    "devto": "https://dev.to/import",
                }
                import_url = import_urls.get(platform_name, f"https://{platform_name}.com")

                # Create a result for import mode
                result = type("Result", (), {
                    "success": True,
                    "requires_confirmation": True,
                    "is_import_mode": True,
                    "canonical_url": article.canonical_url,
                    "import_url": import_url,
                    "article_id": None,
                    "url": None,
                    "error": None,
                })()

            # Handle manual mode (--manual flag or auto-detected from key)
            elif use_manual:
                manual_content = platform.format_for_manual(
                    article if is_rewritten else article_for_platform(article, platform)
                )
                compose_url = platform.compose_url or f"https://{platform_name}.com"

                # Check content length if applicable
                max_len = platform.max_content_length
                if max_len and len(manual_content) > max_len:
                    results.append({
                        "platform": platform_name,
                        "success": False,
                        "error": (
                            f"Content too long:"
                            f" {len(manual_content)} chars"
                            f" (limit: {max_len})"
                        ),
                        "url": None,
                        "id": None,
                    })
                    continue

                # Create a result that requires confirmation
                result = type("Result", (), {
                    "success": True,
                    "requires_confirmation": True,
                    "manual_content": manual_content,
                    "compose_url": compose_url,
                    "article_id": None,
                    "url": None,
                    "error": None,
                })()
            else:
                from .publishing import (
                    PublishRequest,
                    RewriteOptions,
                    ThreadOptions,
                    publish_and_record,
                )
                if not silent:
                    console.print(f"[dim]Publishing to {_plain(platform_name)}...[/dim]")
                result = publish_and_record(PublishRequest(
                    Path(file), platform_name, draft=draft,
                    rewrite=RewriteOptions(
                        content=rewrite_content,
                        author=explicit_rewrite_author if auto_rewrite else rewrite_author,
                        auto=auto_rewrite,
                        provider=llm_provider, retry_count=auto_rewrite_retry,
                        truncate=auto_rewrite_truncate),
                    thread=ThreadOptions(thread, thread_style)),
                    source_article=source_article, silent=silent, console=console)

            # Handle manual/import mode confirmation flow
            if result.requires_confirmation:
                console.print()

                # Import mode: show URL to import from
                if getattr(result, 'is_import_mode', False):
                    console.print(Panel(
                        f"[bold]Import from:[/bold] {_plain(result.canonical_url)}",
                        title=f"[bold]Import to {platform_name}[/bold]",
                    ))
                    console.print(f"Go to: {_plain(result.import_url)}")
                    target_url = result.import_url
                else:
                    # Manual mode: show content to copy
                    console.print(Panel(
                        _plain(result.manual_content),
                        title=f"[bold]Copy this to {platform_name}[/bold]",
                        subtitle=f"{len(result.manual_content)} characters",
                    ))

                    # Copy to clipboard
                    try:
                        pyperclip.copy(result.manual_content)
                        console.print("[green]✓ Copied to clipboard[/green]")
                    except Exception:
                        console.print(
                            "[yellow]Could not copy to clipboard"
                            " (install xclip/xsel on Linux)[/yellow]"
                        )

                    console.print(f"Compose at: {_plain(result.compose_url)}")
                    target_url = result.compose_url

                # Open browser unless --no-browser or --yes (Claude will tell user)
                if not no_browser and not yes:
                    webbrowser.open(target_url)
                    console.print("[dim]Browser opened[/dim]")

                # Ask for confirmation (skip if --yes)
                console.print()
                if yes:
                    console.print(
                        f"[dim]--yes flag set, assuming successful"
                        f" post to {platform_name}[/dim]"
                    )
                    posted = True
                else:
                    posted = click.confirm(
                        f"Did you successfully post to {platform_name}?",
                        default=False,
                    )

                if posted:
                    if yes:
                        post_url = ""  # Skip URL prompt in --yes mode
                    else:
                        post_url = click.prompt(
                            "Enter the post URL (or press enter to skip)",
                            default="",
                            show_default=False,
                        )

                    # Record to registry
                    mode_id = "import" if getattr(result, 'is_import_mode', False) else "manual"
                    record_publication(
                        canonical_url=article.canonical_url,
                        platform=platform_name,
                        article_id=mode_id,
                        url=post_url or None,
                        title=article.title,
                        source_file=Path(file).resolve(),
                        typed_path=file,
                        rewritten=is_rewritten,
                        rewrite_author=rewrite_author if is_rewritten else None,
                        posted_content=posted_content if is_rewritten else None,
                        earlier_url=article.earlier_url,
                    )

                    is_import = getattr(result, 'is_import_mode', False)
                    mode_label = "(import)" if is_import else "(manual)"
                    results.append({
                        "platform": platform_name,
                        "success": True,
                        "error": None,
                        "url": post_url or mode_label,
                        "id": mode_id,
                    })
                    console.print(f"[green]✓ Recorded publication to {platform_name}[/green]")
                else:
                    results.append({
                        "platform": platform_name,
                        "success": False,
                        "error": "User cancelled",
                        "url": None,
                        "id": None,
                    })
                    console.print("[yellow]Not recorded in registry[/yellow]")

                continue  # Skip normal result handling

            # Normal (non-manual) result handling
            result_data = {
                "platform": platform_name,
                "success": result.success,
                "error": result.error,
                "url": result.url,
                "id": result.article_id,
            }

            # Add thread info if this was a thread
            # (check for True explicitly to handle Mock objects)
            is_thread_result = getattr(result, 'is_thread', None) is True
            if is_thread_result:
                result_data["is_thread"] = True
                result_data["thread_ids"] = getattr(result, 'thread_ids', None)
                result_data["thread_urls"] = getattr(result, 'thread_urls', None)

            results.append(result_data)

            if result.recording_error:
                result_data["remote_published"] = result.remote_success

        except Exception as e:
            results.append({
                "platform": platform_name,
                "success": False,
                "error": str(e),
                "url": None,
                "id": None,
            })
            # Record failure in registry for retry tracking
            if article.canonical_url:
                record_failure(
                    canonical_url=article.canonical_url,
                    platform=platform_name,
                    error_msg=str(e),
                    title=article.title,
                    source_file=Path(file).resolve(),
                    typed_path=file,
                    earlier_url=article.earlier_url,
                )

    # Calculate summary
    success_count = sum(1 for r in results if r["success"])
    fail_count = len(results) - success_count

    # JSON output mode
    if json_output:
        json_results = []
        for r in results:
            result_obj = {
                "platform": r["platform"],
                "success": r["success"],
            }
            if r["success"]:
                result_obj["article_id"] = r.get("id")
                result_obj["url"] = r["url"]
                result_obj["action"] = "published"
            else:
                result_obj["error"] = r["error"]
                # Add suggestion for content length errors
                if r["error"] and "too long" in r["error"].lower():
                    result_obj["suggestion"] = {
                        "flag": "--rewrite",
                        "reason": "short-form platform",
                    }
            for field_name in ("remote_published", "is_thread", "thread_ids", "thread_urls"):
                if field_name in r:
                    result_obj[field_name] = r[field_name]
            if r.get("remote_published"):
                result_obj["article_id"] = r.get("id")
                result_obj["url"] = r.get("url")
            json_results.append(result_obj)

        output = {
            "command": "publish",
            "file": file,
            "title": article.title,
            "canonical_url": article.canonical_url,
            "results": json_results,
            "skipped": skipped_platforms if batch else [],
            "summary": {
                "succeeded": success_count,
                "failed": fail_count,
                "skipped": len(skipped_platforms) if batch else 0,
            },
        }
        print(json_module.dumps(output, indent=2))
        return

    # Display results table (non-JSON mode)
    console.print()
    table = Table(title=f"Publishing Results: {_plain(article.title)}")
    table.add_column("Platform", style="cyan")
    table.add_column("Status")
    table.add_column("URL / Error")

    for r in results:
        if r["success"]:
            status = "[green]✓ Published[/green]"
            detail = _plain(r["url"]) if r["url"] else "[dim]no url[/dim]"
        else:
            status = "[red]✗ Failed[/red]"
            detail = f"[red]{_plain(r['error'])}[/red]"

        table.add_row(_plain(r["platform"]), status, detail)

    console.print(table)

    # Summary
    if fail_count == 0:
        console.print(f"\n[green]All {success_count} platform(s) published successfully.[/green]")
    elif success_count == 0:
        console.print(f"\n[red]All {fail_count} platform(s) failed.[/red]")
        raise SystemExit(1)
    else:
        console.print(f"\n[yellow]{success_count} succeeded, {fail_count} failed.[/yellow]")
        raise SystemExit(2)  # Partial failure


@cli.command(name="list")
@click.argument("platform", required=False, default=None)
@click.option("--limit", "-n", default=10, help="Number of articles to show")
@click.option("--verbose", "-v", is_flag=True, help="Show all columns")
@click.option("--remote", "-r", is_flag=True, help="Query platform API instead of registry")
@click.option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(["table", "urls", "json"]),
    default="table",
    help="Output format: table (default), urls (one per line), json",
)
@click.option(
    "--group-by",
    "group_by",
    type=click.Choice(["platform", "article"]),
    default=None,
    help="Group results by platform or article (only when listing all platforms)",
)
def list_articles(
    platform: str | None, limit: int, verbose: bool,
    remote: bool, output_format: str, group_by: str | None,
):
    """List your crossposted articles.

    Without PLATFORM argument, shows all publications across all platforms.
    With PLATFORM argument, shows only that platform's publications.

    By default, shows articles from your local registry (what you've published).
    Use --remote to query the platform's API directly (requires PLATFORM).
    """
    import json as json_module

    # --remote requires a specific platform
    if remote and not platform:
        console.print("[red]Error: --remote requires a PLATFORM argument[/red]")
        console.print("[dim]Example: crier list devto --remote[/dim]")
        raise SystemExit(1)

    if remote:
        # Query platform API directly (old behavior)
        api_key = get_api_key(platform)
        if not api_key:
            console.print(f"[red]No API key configured for {platform}[/red]")
            return

        try:
            platform_cls = get_platform(platform)
            plat = platform_cls(api_key)
            articles = plat.list_articles(limit)

            if not articles:
                console.print(f"No articles found on {platform}.")
                return

            # JSON output
            if output_format == "json":
                print(json_module.dumps(articles, indent=2))
                return

            # URLs only output
            if output_format == "urls":
                for article in articles:
                    url = article.get("url", "")
                    if url:
                        print(url)
                return

            # Table output
            table = Table(title=f"Articles on {platform} (remote)")
            table.add_column("Title", style="green")
            table.add_column("URL", style="blue", no_wrap=True)

            for article in articles[:limit]:
                table.add_row(
                    article.get("title", "")[:60],
                    article.get("url", ""),
                )

            console.print(table)

        except Exception as e:
            console.print(f"[red]Error:[/red] {e}")
        return

    # Handle no platform specified - show all publications
    if platform is None:
        all_publications = []
        for plat_name in PLATFORMS:
            pubs = get_platform_publications(plat_name)
            for pub in pubs:
                pub["platform"] = plat_name
            all_publications.extend(pubs)

        if not all_publications:
            console.print("No articles in registry.")
            console.print(
                "[dim]Publish something first with:"
                " crier publish <file> --to <platform>[/dim]"
            )
            return

        # Sort by published_at descending
        all_publications.sort(key=lambda x: x.get("published_at", ""), reverse=True)
        all_publications = all_publications[:limit]

        # JSON output
        if output_format == "json":
            print(json_module.dumps(all_publications, indent=2))
            return

        # URLs only output
        if output_format == "urls":
            for pub in all_publications:
                url = pub.get("platform_url", "")
                if url:
                    print(url)
            return

        # Table output - group by article shows unique articles with their platforms
        if group_by == "article":
            # Group by canonical_url
            from collections import defaultdict
            by_article: dict[str, list[dict]] = defaultdict(list)
            for pub in all_publications:
                by_article[pub.get("canonical_url", "")].append(pub)

            table = Table(title="Your publications (grouped by article)")
            table.add_column("Title", style="green", max_width=40)
            table.add_column("Platforms", style="cyan")
            table.add_column("Source", style="dim", max_width=30)

            for canonical_url, pubs in by_article.items():
                platforms_str = ", ".join(sorted(set(p["platform"] for p in pubs)))
                title = pubs[0].get("title", "")[:40] if pubs else ""
                source = pubs[0].get("source_file", "")[:30] if pubs else ""
                table.add_row(title, platforms_str, source)

            console.print(table)
        else:
            # Default or group_by == "platform": show all with platform column
            table = Table(title="Your publications (all platforms)")
            if verbose:
                table.add_column("Title", style="green", max_width=30)
                table.add_column("Platform", style="cyan")
                table.add_column("Source", style="dim", max_width=25)
                table.add_column("URL", style="blue")
                table.add_column("Rewritten", style="yellow", max_width=10)

                for pub in all_publications:
                    rewritten = "Yes" if pub.get("rewritten") else ""
                    if pub.get("rewrite_author"):
                        rewritten = pub.get("rewrite_author")
                    table.add_row(
                        (pub.get("title") or "")[:30],
                        pub.get("platform", ""),
                        (pub.get("source_file") or "")[:25],
                        pub.get("platform_url", ""),
                        rewritten,
                    )
            else:
                table.add_column("Title", style="green", max_width=40)
                table.add_column("Platform", style="cyan")
                table.add_column("URL", style="blue")

                for pub in all_publications:
                    table.add_row(
                        (pub.get("title") or "")[:40],
                        pub.get("platform", ""),
                        pub.get("platform_url", ""),
                    )

            console.print(table)
        return

    # Default: read from registry for specific platform (what YOU have published)
    publications = get_platform_publications(platform)

    if not publications:
        console.print(f"No articles published to {platform} in registry.")
        console.print("[dim]Use --remote to query the platform API directly.[/dim]")
        return

    # Sort by published_at descending
    publications.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    publications = publications[:limit]

    # JSON output
    if output_format == "json":
        print(json_module.dumps(publications, indent=2))
        return

    # URLs only output
    if output_format == "urls":
        for pub in publications:
            url = pub.get("platform_url", "")
            if url:
                print(url)
        return

    # Table output
    table = Table(title=f"Your publications to {platform}")

    if verbose:
        table.add_column("Title", style="green", max_width=35)
        table.add_column("Source", style="cyan", max_width=30)
        table.add_column("Platform URL", style="blue")
        table.add_column("Rewritten", style="yellow", max_width=10)

        for pub in publications:
            rewritten = "Yes" if pub.get("rewritten") else ""
            if pub.get("rewrite_author"):
                rewritten = pub.get("rewrite_author")
            table.add_row(
                (pub.get("title") or "")[:35],
                (pub.get("source_file") or "")[:30],
                pub.get("platform_url", ""),
                rewritten,
            )
    else:
        table.add_column("Title", style="green")
        table.add_column("Platform URL", style="blue", no_wrap=True)

        for pub in publications:
            table.add_row(
                (pub.get("title") or "")[:50],
                pub.get("platform_url", ""),
            )

    console.print(table)


@cli.command()
@click.option("--json", "json_output", is_flag=True, help="Output result as JSON")
def doctor(json_output: bool):
    """Check configuration and validate API keys."""
    import json as json_module

    table = Table(title="Platform Health Check")
    table.add_column("Platform", style="cyan")
    table.add_column("Status")
    table.add_column("Details")

    healthy = 0
    unhealthy = 0
    manual_count = 0
    json_platforms = []

    if not json_output:
        console.print("\n[bold]Crier Doctor[/bold]")
        console.print("[dim]Checking your configuration...[/dim]\n")

    for name in PLATFORMS:
        api_key = get_api_key(name)

        # Check if configured for import mode
        if is_import_mode_key(api_key):
            table.add_row(
                name,
                "[cyan]📥 Import mode[/cyan]",
                "User imports from canonical URL"
            )
            json_platforms.append({"name": name, "status": "import", "details": "User imports from canonical URL"})
            manual_count += 1  # Count with manual for stats
            continue

        # Check if configured for manual mode
        if is_manual_mode_key(api_key):
            table.add_row(
                name,
                "[blue]📋 Manual mode[/blue]",
                "Copy-paste (no API)"
            )
            json_platforms.append({"name": name, "status": "manual", "details": "Copy-paste (no API)"})
            manual_count += 1
            continue

        if not api_key and not is_platform_configured(name):
            table.add_row(
                name,
                "[dim]○ Not configured[/dim]",
                "[dim]No API key set[/dim]"
            )
            json_platforms.append({"name": name, "status": "not_configured", "details": "No API key set"})
            continue

        # Try to validate the API key by making a simple request
        try:
            platform_cls = get_platform(name)
            platform = platform_cls(api_key)

            # Try list_articles as a health check (most platforms support it)
            # This is a read-only operation that validates auth
            platform.list_articles(limit=1)

            table.add_row(
                name,
                "[green]✓ Healthy[/green]",
                "API key valid"
            )
            json_platforms.append({"name": name, "status": "healthy", "details": "API key valid"})
            healthy += 1

        except NotImplementedError:
            # Platform doesn't support listing (e.g., Medium, Twitter copy-paste)
            table.add_row(
                name,
                "[yellow]? Configured[/yellow]",
                "Cannot verify (no list support)"
            )
            json_platforms.append({"name": name, "status": "healthy", "details": "Cannot verify (no list support)"})
            healthy += 1  # Count as healthy since it's configured

        except Exception as e:
            error_msg = str(e)[:50]
            table.add_row(
                name,
                "[red]✗ Error[/red]",
                f"[red]{error_msg}[/red]"
            )
            json_platforms.append({"name": name, "status": "unhealthy", "details": error_msg})
            unhealthy += 1

    if json_output:
        total_configured = healthy + unhealthy + manual_count
        output = {
            "command": "doctor",
            "platforms": json_platforms,
            "summary": {
                "configured": total_configured,
                "total": len(PLATFORMS),
                "healthy": healthy,
                "unhealthy": unhealthy,
                "manual": manual_count,
            },
        }
        print(json_module.dumps(output, indent=2))
        return

    console.print(table)

    # Summary
    total_configured = healthy + unhealthy + manual_count
    console.print("\n[bold]Summary:[/bold]")
    console.print(f"  Configured: {total_configured}/{len(PLATFORMS)} platforms")

    if unhealthy > 0:
        console.print(f"  [red]Unhealthy: {unhealthy}[/red]")
    if healthy > 0:
        console.print(f"  [green]Healthy: {healthy}[/green]")
    if manual_count > 0:
        console.print(f"  [blue]Manual mode: {manual_count}[/blue]")

    if unhealthy > 0:
        console.print("\n[yellow]Tip: Check your API keys for failing platforms.[/yellow]")
    elif healthy > 0 or manual_count > 0:
        console.print("\n[green]All configured platforms are ready![/green]")
    else:
        console.print("\n[dim]No platforms configured yet.[/dim]")
        console.print("[dim]Run: crier config set <platform>.api_key YOUR_KEY[/dim]")
        console.print("[dim]Or for manual mode: crier config set <platform>.api_key manual[/dim]")


@cli.command()
@click.argument("platforms", nargs=-1)
@click.option(
    "--apply", "apply_changes", is_flag=True,
    help="Apply changes (backfill untracked, soft-delete gone). Default is dry-run.",
)
@click.option("--limit", type=int, default=100, help="Max live posts to fetch per platform.")
@click.option("--json", "json_output", is_flag=True, help="Output result as JSON.")
def reconcile(platforms: tuple[str, ...], apply_changes: bool, limit: int, json_output: bool):
    """Reconcile live platform state with the registry.

    Diffs each API platform's live post list against the registry and reports
    three buckets: in-sync, untracked-live (on the platform but missing from the
    registry), and gone-from-platform (registry says published but no longer
    live). Default is dry-run; pass --apply to backfill untracked publications
    and soft-delete gone ones. With no platform arguments, reconciles all
    configured API platforms.
    """
    import json as json_module

    from .reconcile import reconcile as run_reconcile

    plats = list(platforms) if platforms else None
    reports = run_reconcile(plats, apply=apply_changes, limit=limit)

    if json_output:
        out: dict = {"command": "reconcile", "applied": apply_changes, "platforms": {}}
        for name, rep in reports.items():
            out["platforms"][name] = {
                "error": rep.error,
                "in_both": len(rep.in_both),
                "untracked_live": [
                    {"title": e.title, "live_id": e.live_id, "live_url": e.live_url}
                    for e in rep.untracked_live
                ],
                "unverified": [
                    {"title": e.title, "canonical_url": e.canonical_url}
                    for e in rep.unverified
                ],
                "gone_from_platform": [
                    {"title": e.title, "canonical_url": e.canonical_url}
                    for e in rep.gone_from_platform
                ],
            }
        print(json_module.dumps(out, indent=2))
        return

    total_untracked = 0
    total_gone = 0
    for name, rep in reports.items():
        if rep.error:
            console.print(f"[yellow]{name}: {rep.error}[/yellow]")
            continue
        total_untracked += len(rep.untracked_live)
        total_gone += len(rep.gone_from_platform)
        console.print(
            f"\n[bold]{name}[/bold]: "
            f"[green]{len(rep.in_both)} in sync[/green], "
            f"[yellow]{len(rep.untracked_live)} untracked[/yellow], "
            f"[red]{len(rep.gone_from_platform)} gone[/red], "
            f"{len(rep.unverified)} unverified (listing incomplete)"
        )
        for e in rep.untracked_live:
            console.print(
                f"  [yellow]untracked[/yellow] {(e.title or '')[:50]} (id={e.live_id})"
            )
        for e in rep.gone_from_platform:
            console.print(
                f"  [red]gone[/red] {(e.title or '')[:50]} ({e.canonical_url})"
            )

    console.print()
    if apply_changes:
        console.print(
            f"[green]Applied: backfilled {total_untracked}, "
            f"soft-deleted {total_gone}.[/green]"
        )
    elif total_untracked or total_gone:
        console.print(
            f"[dim]{total_untracked} untracked + {total_gone} gone. "
            f"Re-run with --apply to fix the registry.[/dim]"
        )
    else:
        console.print("[green]Registry is in sync with all platforms.[/green]")


@cli.command(name="platforms")
def show_platforms():
    """Show all available platforms with their status and descriptions.

    Lists each platform with its configuration status, mode (API/manual/import),
    character limits, and a brief description.
    """
    table = Table(title="Available Platforms")
    table.add_column("Platform", style="cyan")
    table.add_column("Status")
    table.add_column("Mode")
    table.add_column("Limit", justify="right")
    table.add_column("Description", style="dim")

    for name in sorted(PLATFORMS.keys()):
        platform_cls = PLATFORMS[name]
        api_key = get_api_key(name)

        # Determine status
        if is_import_mode_key(api_key):
            status = "[cyan]✓ Import mode[/cyan]"
            mode = "import"
        elif is_manual_mode_key(api_key):
            status = "[blue]✓ Manual mode[/blue]"
            mode = "paste"
        elif api_key and is_platform_configured(name):
            status = "[green]✓ Configured[/green]"
            mode = "API"
        else:
            status = "[dim]✗ Not configured[/dim]"
            mode = "-"

        # Get character limit
        max_len = getattr(platform_cls, 'max_content_length', None)
        limit_str = f"{max_len}" if max_len else "-"

        # Get description
        description = getattr(platform_cls, 'description', "Publishing platform")

        table.add_row(name, status, mode, limit_str, description)

    console.print(table)

    # Setup hint
    console.print()
    console.print("[dim]Setup: crier config set <platform>.api_key YOUR_KEY[/dim]")

    # Show API key URLs for unconfigured platforms
    unconfigured = [name for name in PLATFORMS if not get_api_key(name)]
    if unconfigured:
        console.print()
        console.print("[bold]Get API keys:[/bold]")
        for name in sorted(unconfigured)[:5]:  # Show up to 5
            platform_cls = PLATFORMS[name]
            url = getattr(platform_cls, 'api_key_url', None)
            if url:
                console.print(f"  {name}: {url}")
        if len(unconfigured) > 5:
            console.print(f"  [dim]... and {len(unconfigured) - 5} more[/dim]")


@cli.group()
def config():
    """Manage crier configuration."""
    pass


@config.command(name="set")
@click.argument("key")
@click.argument("value")
def config_set(key: str, value: str):
    """Set a configuration value (e.g., devto.api_key, site_base_url).

    \b
    On or off (true/false):
        drop_repeated_title  Drop a first H1 that repeats the title, on long-form platforms
        hugo_permalinks      Ask an installed Hugo for page addresses (needs site_root)
    """
    from .config import (
        BOOLEAN_SETTINGS,
        get_site_base_url,
        get_site_root,
        set_boolean_setting,
        set_site_base_url,
    )

    parts = key.split(".")

    if key in BOOLEAN_SETTINGS:
        enabled = click.BOOL.convert(value, None, None)
        set_boolean_setting(key, enabled)
        console.print(f"[green]Set {key}: {str(enabled).lower()}[/green]")
        if key == "hugo_permalinks" and enabled and not (get_site_root() and get_site_base_url()):
            console.print(
                "[yellow]Also set site_root (your Hugo project) and site_base_url"
                " in the config file.[/yellow]"
            )
    elif key == "site_base_url":
        set_site_base_url(value)
        console.print(f"[green]Set site_base_url: {value}[/green]")
        console.print(
            "[dim]Canonical URLs will be auto-inferred for"
            " content without explicit canonical_url.[/dim]"
        )
    elif len(parts) == 2 and parts[1] == "api_key":
        platform = parts[0]
        set_api_key(platform, value)
        console.print(f"[green]Set API key for {platform}[/green]")
    else:
        console.print(f"[red]Unknown config key: {key}[/red]")
        console.print("Use: crier config set <platform>.api_key <value>")
        console.print("     crier config set site_base_url <url>")
        console.print(f"     crier config set {'|'.join(BOOLEAN_SETTINGS)} true|false")


@config.command(name="get")
@click.argument("key")
@click.option("--json", "json_output", is_flag=True, help="Output as JSON")
def config_get(key: str, json_output: bool):
    """Get a configuration value by key path.

    Supports dot notation for nested keys:
        crier config get llm.model
        crier config get platforms.devto.api_key
        crier config get site_base_url
    """
    import json as json_module

    from .config import load_config as _load_config

    cfg = _load_config()

    # Navigate dot notation path
    parts = key.split(".")
    value = cfg
    for part in parts:
        if isinstance(value, dict) and part in value:
            value = value[part]
        else:
            value = None
            break

    if json_output:
        print(json_module.dumps({"key": key, "value": value}))
    else:
        if value is None:
            console.print(f"[yellow]Key not found: {key}[/yellow]")
            raise SystemExit(1)
        else:
            # For simple values, just print them
            if isinstance(value, (str, int, float, bool)):
                console.print(str(value))
            else:
                # For complex values (dict/list), use JSON-like format
                console.print(json_module.dumps(value, indent=2))


@config.command(name="show")
def config_show():
    """Show current configuration (hides API keys)."""
    from .config import (
        get_api_key_source,
        get_config_path,
    )

    # Show paths first
    console.print("\n[bold]Configuration Paths[/bold]")

    global_path = get_config_path()
    global_status = "[green]found[/green]" if global_path.exists() else "[dim]not found[/dim]"
    console.print(f"  Config: {global_path} ({global_status})")

    registry_path = get_registry_path()
    registry_status = "[green]found[/green]" if registry_path.exists() else "[dim]not found[/dim]"
    console.print(f"  Registry:      {registry_path} ({registry_status})")
    console.print()

    cfg = load_config()

    if not cfg:
        console.print("No configuration found.")
        return

    # Show content paths with source
    content_paths = get_content_paths()
    if content_paths:
        from .config import get_project_root
        project_root = get_project_root()
        console.print("[bold]Content Paths[/bold]")
        for p in content_paths:
            path_obj = Path(p)
            if not path_obj.is_absolute():
                path_obj = project_root / path_obj
            if path_obj.exists():
                console.print(f"  [green]✓[/green] {p}")
            else:
                console.print(f"  [red]✗[/red] {p} [dim](not found)[/dim]")
        console.print()

    # Show site_base_url (for canonical URL inference)
    from .config import get_site_base_url
    site_base_url = get_site_base_url()
    if site_base_url:
        console.print("[bold]Site Base URL[/bold] [dim](for canonical URL inference)[/dim]")
        console.print(f"  {site_base_url}")
        console.print()
    else:
        console.print("[bold]Site Base URL[/bold] [dim](for canonical URL inference)[/dim]")
        console.print("  [dim]Not configured - canonical_url required in front matter[/dim]")
        console.print("  [dim]Set with: crier config set site_base_url https://yoursite.com[/dim]")
        console.print()

    from .config import BOOLEAN_SETTINGS
    if enabled := [key for key in BOOLEAN_SETTINGS if cfg.get(key) is True]:
        console.print("[bold]Turned On[/bold]")
        for key in enabled:
            console.print(f"  {key}")
        console.print()

    # Show exclude patterns
    from .config import (
        DEFAULT_EXCLUDE_PATTERNS,
        DEFAULT_FILE_EXTENSIONS,
        get_default_profile,
        get_exclude_patterns,
        get_file_extensions,
        get_rewrite_author,
    )
    exclude_patterns = get_exclude_patterns()
    if not exclude_patterns:
        console.print("[bold]Exclude Patterns[/bold] [dim](not configured)[/dim]")
        console.print(
            "  [dim]None - all .md files included."
            " Run 'crier init' to set defaults.[/dim]"
        )
    else:
        is_default = exclude_patterns == DEFAULT_EXCLUDE_PATTERNS
        label = 'default' if is_default else 'custom'
        console.print(f"[bold]Exclude Patterns[/bold] [dim]({label})[/dim]")
        for pattern in exclude_patterns:
            console.print(f"  • {pattern}")
    console.print()

    # Show file extensions
    file_extensions = get_file_extensions()
    if not file_extensions:
        console.print("[bold]File Extensions[/bold] [dim](not configured)[/dim]")
        console.print("  [dim]Using default: .md. Run 'crier init' to set explicitly.[/dim]")
    else:
        is_default = file_extensions == DEFAULT_FILE_EXTENSIONS
        label = 'default' if is_default else 'custom'
        console.print(f"[bold]File Extensions[/bold] [dim]({label})[/dim]")
        console.print(f"  {', '.join(file_extensions)}")
    console.print()

    # Show default profile
    default_profile = get_default_profile()
    if default_profile:
        console.print("[bold]Default Profile[/bold]")
        console.print(f"  {default_profile}")
    else:
        console.print("[bold]Default Profile[/bold] [dim](not set)[/dim]")
        console.print("  [dim]Platform must be specified with --to or --profile[/dim]")
    console.print()

    # Show rewrite author
    rewrite_author = get_rewrite_author()
    if rewrite_author:
        console.print("[bold]Rewrite Author[/bold]")
        console.print(f"  {rewrite_author}")
    else:
        console.print("[bold]Rewrite Author[/bold] [dim](not set)[/dim]")
        console.print("  [dim]Use --rewrite-author to specify when publishing rewrites[/dim]")
    console.print()

    # Show platforms with source
    table = Table(title="Configured Platforms")
    table.add_column("Platform", style="cyan")
    table.add_column("API Key", style="green")
    table.add_column("Source", style="dim")

    platforms = cfg.get("platforms", {})
    for name, settings in platforms.items():
        api_key = get_api_key(name)  # Get actual key (may be from env)
        if api_key:
            masked = api_key[:4] + "..." + api_key[-4:] if len(api_key) > 8 else "****"
        else:
            masked = "[dim]not set[/dim]"

        source = get_api_key_source(name)
        source_display = {
            "env": "[yellow]env var[/yellow]",
            "global": "global",
            None: "[dim]—[/dim]",
        }.get(source, source)

        table.add_row(name, masked, source_display)

    console.print(table)

    # Show profiles
    all_profiles = cfg.get("profiles", {})

    if all_profiles:
        console.print()
        profile_table = Table(title="Profiles")
        profile_table.add_column("Name", style="cyan")
        profile_table.add_column("Platforms", style="green")

        for name, plats in all_profiles.items():
            profile_table.add_row(name, ", ".join(plats))

        console.print(profile_table)

    # Show all available platforms
    console.print()
    available_table = Table(title="Available Platforms")
    available_table.add_column("Platform", style="cyan")
    available_table.add_column("Status")

    for name in PLATFORMS:
        api_key = get_api_key(name)
        if api_key:
            status = "[green]Configured[/green]"
        else:
            status = "[dim]Not configured[/dim]"
        available_table.add_row(name, status)

    console.print(available_table)


@config.group()
def profile():
    """Manage publishing profiles."""
    pass


@profile.command(name="set")
@click.argument("name")
@click.argument("platforms", nargs=-1, required=True)
def profile_set(name: str, platforms: tuple[str, ...]):
    """Create or update a profile.

    Example: crier config profile set blogs devto hashnode ghost
    """
    set_profile(name, list(platforms))
    console.print(f"[green]Profile '{name}' set to: {', '.join(platforms)}[/green]")


@profile.command(name="show")
@click.argument("name", required=False)
def profile_show(name: str | None):
    """Show profiles (all or a specific one)."""
    profiles = get_all_profiles()

    if not profiles:
        console.print("[yellow]No profiles defined yet.[/yellow]")
        console.print("[dim]Create one with: crier config profile set <name> <platforms>[/dim]")
        return

    if name:
        if name not in profiles:
            console.print(f"[red]Profile '{name}' not found.[/red]")
            return

        expanded = get_profile(name)
        console.print(f"[bold]Profile: {name}[/bold]")
        console.print(f"Defined as: {', '.join(profiles[name])}")
        if expanded != profiles[name]:
            console.print(f"Expands to: {', '.join(expanded or [])}")
    else:
        table = Table(title="Publishing Profiles")
        table.add_column("Name", style="cyan")
        table.add_column("Platforms", style="green")
        table.add_column("Expanded", style="dim")

        for pname, plats in profiles.items():
            expanded = get_profile(pname)
            expanded_str = ", ".join(expanded or []) if expanded != plats else ""
            table.add_row(pname, ", ".join(plats), expanded_str)

        console.print(table)


@profile.command(name="delete")
@click.argument("name")
def profile_delete(name: str):
    """Delete a profile."""
    cfg = load_config()
    profiles = cfg.get("profiles", {})

    if name not in profiles:
        console.print(f"[red]Profile '{name}' not found.[/red]")
        return

    del profiles[name]
    cfg["profiles"] = profiles

    from .config import save_config
    save_config(cfg)

    console.print(f"[green]Profile '{name}' deleted.[/green]")


@config.group()
def content():
    """Manage content paths for scanning."""
    pass


@content.command(name="add")
@click.argument("path")
def content_add(path: str):
    """Add a content path.

    Example: crier config content add content/posts
    """
    add_content_path(path)
    console.print(f"[green]Added content path: {path}[/green]")


@content.command(name="remove")
@click.argument("path")
def content_remove(path: str):
    """Remove a content path."""
    if remove_content_path(path):
        console.print(f"[green]Removed content path: {path}[/green]")
    else:
        console.print(f"[red]Content path not found: {path}[/red]")


@content.command(name="show")
def content_show():
    """Show configured content paths."""
    paths = get_content_paths()

    if not paths:
        console.print("[yellow]No content paths configured.[/yellow]")
        console.print("[dim]Add one with: crier config content add <path>[/dim]")
        return

    console.print("[bold]Content Paths:[/bold]")
    for p in paths:
        path_obj = Path(p)
        if path_obj.exists():
            console.print(f"  [green]✓[/green] {p}")
        else:
            console.print(f"  [red]✗[/red] {p} [dim](not found)[/dim]")


@content.command(name="set")
@click.argument("paths", nargs=-1, required=True)
def content_set(paths: tuple[str, ...]):
    """Set content paths (replaces existing).

    Example: crier config content set content/posts content/blog
    """
    set_content_paths(list(paths))
    console.print(f"[green]Content paths set to: {', '.join(paths)}[/green]")


# --- LLM Config Commands ---

@config.group()
def llm():
    """Manage LLM configuration for auto-rewrite."""
    pass


def _get_llm_config_sources() -> dict[str, str]:
    """Get the source of each LLM config value (env, config, default, or unset)."""
    sources = {}
    global_config = load_global_config()

    # Check api_key source
    if os.environ.get("OPENAI_API_KEY"):
        sources["api_key"] = "env (OPENAI_API_KEY)"
    elif global_config.get("llm", {}).get("api_key"):
        sources["api_key"] = "config"
    else:
        sources["api_key"] = "unset"

    # Check base_url source
    if os.environ.get("OPENAI_BASE_URL"):
        sources["base_url"] = "env (OPENAI_BASE_URL)"
    elif global_config.get("llm", {}).get("base_url"):
        sources["base_url"] = "config"
    else:
        # Check if it's using the default (when api_key is set)
        llm_config = get_llm_config()
        if llm_config.get("base_url"):
            sources["base_url"] = "default"
        else:
            sources["base_url"] = "unset"

    # Check model source (no env var - config only)
    if global_config.get("llm", {}).get("model"):
        sources["model"] = "config"
    else:
        # Check if it's using the default (when api_key is set)
        llm_config = get_llm_config()
        if llm_config.get("model"):
            sources["model"] = "default"
        else:
            sources["model"] = "unset"

    return sources


def _mask_api_key(key: str | None) -> str:
    """Mask API key for display, showing only first/last few chars."""
    if not key:
        return "[dim]not set[/dim]"
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:4]}...{key[-4:]}"


@llm.command(name="show")
def llm_show():
    """Show current LLM configuration."""
    llm_config = get_llm_config()
    sources = _get_llm_config_sources()

    console.print("[bold]LLM Configuration:[/bold]")
    console.print()

    # Status
    if is_llm_configured():
        console.print("  [green]Status:[/green] configured")
    else:
        console.print("  [yellow]Status:[/yellow] not configured")

    console.print()

    # API Key
    api_key = llm_config.get("api_key")
    masked = _mask_api_key(api_key)
    source = sources['api_key']
    console.print(f"  [bold]api_key:[/bold] {masked} [dim]({source})[/dim]")

    # Base URL
    base_url = llm_config.get("base_url", "")
    if base_url:
        console.print(f"  [bold]base_url:[/bold] {base_url} [dim]({sources['base_url']})[/dim]")
    else:
        console.print(f"  [bold]base_url:[/bold] [dim]not set ({sources['base_url']})[/dim]")

    # Model
    model = llm_config.get("model", "")
    if model:
        console.print(f"  [bold]model:[/bold] {model} [dim]({sources['model']})[/dim]")
    else:
        console.print(f"  [bold]model:[/bold] [dim]not set ({sources['model']})[/dim]")

    # Custom prompt (if set)
    if llm_config.get("rewrite_prompt"):
        console.print("  [bold]rewrite_prompt:[/bold] [dim](custom)[/dim]")

    console.print()

    # Auto-rewrite settings
    console.print("[bold]Auto-rewrite settings:[/bold]")
    temp = llm_config.get("temperature", 0.7)
    retry = llm_config.get("retry_count", 0)
    truncate = llm_config.get("truncate_fallback", False)
    console.print(f"  [bold]temperature:[/bold] {temp}")
    console.print(f"  [bold]retry_count:[/bold] {retry}")
    console.print(f"  [bold]truncate_fallback:[/bold] {truncate}")

    console.print()

    if not is_llm_configured():
        console.print("[dim]Configure with:[/dim]")
        console.print("[dim]  export OPENAI_API_KEY=sk-...  (simplest)[/dim]")
        console.print("[dim]  crier config llm set api_key <key>[/dim]")


@llm.command(name="set")
@click.argument("key", type=click.Choice([
    "api_key", "base_url", "model", "temperature", "retry_count", "truncate_fallback"
]))
@click.argument("value")
def llm_set(key: str, value: str):
    """Set an LLM configuration value.

    KEY is one of: api_key, base_url, model, temperature, retry_count, truncate_fallback

    Examples:
        crier config llm set api_key sk-...
        crier config llm set base_url http://localhost:11434/v1
        crier config llm set model llama3
        crier config llm set temperature 0.8
        crier config llm set retry_count 3
        crier config llm set truncate_fallback true
    """
    if key == "api_key":
        set_llm_config(api_key=value)
    elif key == "base_url":
        set_llm_config(base_url=value)
    elif key == "model":
        set_llm_config(model=value)
    elif key == "temperature":
        try:
            set_llm_config(temperature=float(value))
        except ValueError:
            console.print(f"[red]Error: '{value}' is not a valid number for temperature[/red]")
            raise SystemExit(1)
    elif key == "retry_count":
        try:
            set_llm_config(retry_count=int(value))
        except ValueError:
            console.print(f"[red]Error: '{value}' is not a valid integer for retry_count[/red]")
            raise SystemExit(1)
    elif key == "truncate_fallback":
        set_llm_config(truncate_fallback=value.lower() in ("true", "1", "yes"))

    console.print(f"[green]LLM {key} set successfully.[/green]")

    # Show current config status
    if is_llm_configured():
        console.print("[dim]LLM is now configured and ready to use.[/dim]")
    else:
        llm_config = get_llm_config()
        missing = []
        if not llm_config.get("base_url"):
            missing.append("base_url")
        if not llm_config.get("model"):
            missing.append("model")
        if missing:
            console.print(f"[dim]Still need: {', '.join(missing)}[/dim]")


@llm.command(name="test")
def llm_test():
    """Test LLM connection with a simple request."""
    from .llm import LLMProviderError, get_provider

    if not is_llm_configured():
        console.print("[red]LLM is not configured.[/red]")
        console.print("[dim]Configure with: export OPENAI_API_KEY=sk-...[/dim]")
        raise SystemExit(1)

    llm_config = get_llm_config()
    provider = get_provider(llm_config)

    if not provider:
        console.print("[red]Failed to create LLM provider.[/red]")
        raise SystemExit(1)

    console.print(f"[dim]Testing connection to {llm_config.get('base_url')}...[/dim]")
    console.print(f"[dim]Model: {llm_config.get('model')}[/dim]")
    console.print()

    try:
        result = provider.rewrite(
            title="Test Article",
            body="This is a test article to verify the LLM connection is working properly.",
            max_chars=280,
            platform="test",
        )
        console.print("[green]✓ Connection successful![/green]")
        console.print(f"[dim]Response ({result.tokens_used or '?'} tokens):[/dim]")
        console.print(f"  {result.text}")
    except LLMProviderError as e:
        console.print(f"[red]✗ Connection failed: {e}[/red]")
        raise SystemExit(1)
    except Exception as e:
        console.print(f"[red]✗ Unexpected error: {e}[/red]")
        raise SystemExit(1)


@cli.command()
@click.argument("path", type=click.Path(exists=True), required=False)
@click.option("--to", "-t", "platform_filter", multiple=True,
              help="Only check specific platform(s)")
@click.option("--profile", "-p", "profile_name",
              help="Only check platforms in a profile")
@click.option("--publish", is_flag=True, help="Publish missing content (interactive selection)")
@click.option("--yes", "-y", is_flag=True, help="Publish all missing without prompting")
@click.option("--dry-run", is_flag=True,
              help="Show what would be published without actually publishing")
@click.option("--only-api", is_flag=True,
              help="Only check platforms with API access (skip manual/import/paste)")
@click.option("--long-form", is_flag=True,
              help="Only check long-form platforms (skip those with character limits)")
@click.option("--sample", type=int, default=None,
              help="Randomly sample N items for processing")
@click.option("--include-archived", is_flag=True,
              help="Include archived items (default: skip archived)")
@click.option("--since", "since_date", default=None,
              help="Only include content from this date (e.g., 1w, 7d, 2025-01-01)")
@click.option("--until", "until_date", default=None,
              help="Only include content until this date (e.g., 1w, 7d, 2025-01-01)")
@click.option("--date-source", "date_source", type=click.Choice(["frontmatter", "mtime"]),
              default="frontmatter",
              help="Date source for --since/--until: frontmatter (default) or file mtime")
@click.option("--tag", "-T", "tag_filter", multiple=True,
              help="Only include content with these tags (case-insensitive, OR logic)")
@click.option("--json", "json_output", is_flag=True,
              help="Output results as JSON for automation")
@click.option("--batch", is_flag=True,
              help="Non-interactive batch mode (implies --yes --json --only-api)")
@click.option("--quiet", "-q", is_flag=True,
              help="Suppress non-essential output (for scripting)")
@click.option("--auto-rewrite/--no-auto-rewrite", default=False,
              help="Auto-generate rewrites using configured LLM for short-form platforms")
@click.option("--auto-rewrite-retry", "-R", "auto_rewrite_retry", type=int, default=None,
              help="Retry auto-rewrite N times if output exceeds limit (default from config)")
@click.option("--auto-rewrite-truncate", "auto_rewrite_truncate", is_flag=True, default=None,
              help="Hard-truncate at sentence boundary if retries fail")
@click.option("--verbose", "-v", is_flag=True,
              help="Show detailed output per file")
@click.option("--check", "run_checks", is_flag=True,
              help="Validate content before publishing (skip files that fail)")
@click.option("--failed", is_flag=True,
              help="Show content with recorded publication failures")
@click.option("--retry", is_flag=True,
              help="Re-attempt only previously failed publications")
def audit(path: str | None, platform_filter: tuple[str, ...], profile_name: str | None,
          publish: bool, yes: bool, dry_run: bool, only_api: bool, long_form: bool,
          sample: int | None, include_archived: bool,
          since_date: str | None, until_date: str | None, date_source: str,
          tag_filter: tuple[str, ...], json_output: bool, batch: bool, quiet: bool,
          auto_rewrite: bool, auto_rewrite_retry: int | None, auto_rewrite_truncate: bool | None,
          verbose: bool, run_checks: bool, failed: bool, retry: bool):
    """Audit content to see what's missing from platforms.

    PATH can be a file or directory. If not provided, uses configured content_paths.
    Only files with valid front matter (title) are included.

    Use --publish to interactively select which missing items to publish.
    Use --publish --yes to publish all missing items without prompting.
    Use --publish --dry-run to preview what would be published.

    \b
    Bulk operation filters:
      --only-api        Skip platforms configured for manual/import mode
      --long-form       Skip short-form platforms (bluesky, mastodon, etc.)
      --tag             Filter by tags (case-insensitive, OR logic)
      --sample N        Randomly select N items from the actionable pool

    Use --batch for non-interactive automation (implies --yes --json --only-api).
    """
    import json as json_module

    from .audit import audit_content, exclude_archived

    # Batch mode implies --yes, --json, and --only-api
    if batch:
        yes = True
        json_output = True
        only_api = True

    # Silent mode: suppress non-essential output
    silent = quiet or json_output

    # Handle --failed and --retry modes (alternate code paths)
    if failed or retry:
        failures = get_failures()

        if not failures:
            if json_output:
                print(json_module.dumps({
                    "command": "audit",
                    "mode": "retry" if retry else "failed",
                    "failures": [],
                    "summary": {"total_failures": 0},
                }))
            else:
                console.print("[green]No recorded failures.[/green]")
            return

        if failed and not retry:
            # Just display failures
            if json_output:
                print(json_module.dumps({
                    "command": "audit",
                    "mode": "failed",
                    "failures": failures,
                    "summary": {"total_failures": len(failures)},
                }))
            else:
                table = Table(title="Failed Publications")
                table.add_column("Title", style="cyan")
                table.add_column("Platform", style="yellow")
                table.add_column("Error", style="red")
                table.add_column("When", style="dim")

                for f in failures:
                    title = f.get("title") or f.get("source_file") or f["canonical_url"]
                    error_at = f.get("error_at", "")
                    if error_at:
                        error_at = error_at[:19].replace("T", " ")
                    table.add_row(
                        _plain(str(title)[:40]),
                        _plain(f["platform"]),
                        _plain(str(f["error"])[:60]),
                        error_at,
                    )

                console.print(table)
                console.print(
                    f"\n[bold]{len(failures)} failed publication(s)[/bold]"
                )
                console.print(
                    "[dim]Use --retry to re-attempt failed publications.[/dim]"
                )
            return

        if retry:
            # Re-attempt failed publications
            if not silent:
                console.print(
                    f"\n[bold]Retrying {len(failures)} failed publication(s)[/bold]\n"
                )

            from .dispatch import FailedPublication, retry_publication

            def announce_retry(failure: FailedPublication) -> None:
                console.print(
                    f"[dim]Retrying {_plain(failure.platform)}"
                    f" for {_plain(failure.source_file.name)}...[/dim]"
                )

            retry_results = []
            for record in failures:
                failure = FailedPublication.from_record(record)
                attempt = retry_publication(
                    failure, dry_run=dry_run, on_retry=None if silent else announce_retry,
                )
                platform_name = failure.platform
                result_data = {
                    "platform": platform_name,
                    "canonical_url": failure.canonical_url,
                    "success": attempt.success,
                }
                if attempt.problem:
                    result_data["error"] = attempt.error
                    retry_results.append(result_data)
                    continue
                if dry_run:
                    result_data["action"] = attempt.preview_action.value
                    retry_results.append(result_data)
                    continue

                outcome = attempt.outcome
                if attempt.success:
                    result_data["url"] = outcome.url
                    if not silent:
                        console.print(
                            f"  [green]✓ {_plain(platform_name)}:"
                            f" {_plain(outcome.url or 'published')}[/green]"
                        )
                else:
                    result_data.update(
                        error=attempt.error, remote_published=outcome.remote_success,
                        article_id=outcome.article_id, url=outcome.url,
                    )
                    if not silent:
                        console.print(
                            f"  [red]✗ {_plain(platform_name)}: {_plain(attempt.error)}[/red]"
                        )
                retry_results.append(result_data)

            successes = sum(1 for r in retry_results if r["success"])
            fails = len(retry_results) - successes

            if json_output:
                print(json_module.dumps({
                    "command": "audit",
                    "mode": "retry",
                    "results": retry_results,
                    "summary": {
                        "succeeded": successes,
                        "failed": fails,
                    },
                }))
            else:
                console.print(
                    f"\n[bold]Retry complete:"
                    f" {successes} succeeded, {fails} failed[/bold]"
                )

            if fails > 0 and successes > 0:
                raise SystemExit(2)
            elif fails > 0:
                raise SystemExit(1)
            return

    # Initialize LLM provider if auto-rewrite is enabled
    llm_provider = None
    if auto_rewrite:
        from .llm import get_provider

        llm_config = get_llm_config()
        if not llm_config:
            if json_output:
                print(json_module.dumps({
                    "success": False,
                    "error": "--auto-rewrite requires LLM configuration",
                }))
            else:
                console.print(
                    "[red]Error: --auto-rewrite requires"
                    " LLM configuration.[/red]"
                )
                console.print(
                    "[dim]Run 'crier llm set' to configure,"
                    " or 'crier init' for guided setup.[/dim]"
                )
            raise SystemExit(1)
        llm_provider = get_provider(llm_config)

        # Resolve auto-rewrite settings from config if not specified on CLI
        if auto_rewrite_retry is None:
            auto_rewrite_retry = get_llm_retry_count()
        if auto_rewrite_truncate is None:
            auto_rewrite_truncate = get_llm_truncate_fallback()

    # Determine which platforms to check
    check_platforms: list[str] = []

    if profile_name:
        profile_platforms = get_profile(profile_name)
        if profile_platforms is None:
            if json_output:
                print(json_module.dumps({
                    "success": False,
                    "error": f"Unknown profile: {profile_name}",
                }))
            else:
                console.print(f"[red]Unknown profile: {_plain(profile_name)}[/red]")
            raise SystemExit(1)
        check_platforms.extend(profile_platforms)

    if platform_filter:
        check_platforms.extend(platform_filter)

    # Default to all configured platforms
    if not check_platforms:
        check_platforms = [name for name in PLATFORMS if get_api_key(name)]

    # Apply mode filter: only API platforms (skip manual/import)
    if only_api:
        check_platforms = [p for p in check_platforms
                          if get_platform_mode(p) == 'api']

    # Apply content-type filter: only long-form platforms (skip short-form)
    if long_form:
        check_platforms = [p for p in check_platforms
                          if not is_short_form_platform(p)]

    if not check_platforms:
        console.print("[yellow]No platforms configured.[/yellow]")
        return

    # Find content files
    files = _find_content_files(path)

    # Apply date filtering
    if since_date or until_date:
        since_dt = _parse_date_filter(since_date) if since_date else None
        until_dt = _parse_date_filter(until_date) if until_date else None
        files = _filter_files_by_date(files, since_dt, until_dt,
                                      use_mtime=(date_source == "mtime"))

    # Apply tag filtering
    if tag_filter:
        filter_tags = {t.lower().strip() for t in tag_filter}
        filtered_files = []
        for f in files:
            content_tags = _get_content_tags(f)
            # OR logic: include if any tag matches
            if any(tag in filter_tags for tag in content_tags):
                filtered_files.append(f)
        files = filtered_files

    # Archive policy belongs to the audit service.
    if not include_archived:
        files = exclude_archived(files)

    if not files:
        if path:
            console.print(f"[yellow]No content files found in {_plain(path)}[/yellow]")
        else:
            content_paths = get_content_paths()
            if not content_paths:
                console.print("[yellow]No content paths configured.[/yellow]")
                console.print("[dim]Add one with: crier config content add <path>[/dim]")
            else:
                paths_str = ', '.join(content_paths)
                console.print(
                    f"[yellow]No content files found in"
                    f" configured paths: {_plain(paths_str)}[/yellow]"
                )
        return

    n_files = len(files)
    n_plats = len(check_platforms)
    if not silent:
        console.print("\n[bold]Content Audit[/bold]")
        console.print(
            f"[dim]Checking {n_files} file(s)"
            f" against {n_plats} platform(s)[/dim]\n"
        )

    # Build audit table and track actionable items
    table = Table(title="Audit Results")
    table.add_column("File", style="cyan")

    for platform in check_platforms:
        table.add_column(_plain(platform), justify="center")

    report = audit_content(files, check_platforms)
    uptodate_count = report.published_count
    missing_items = list(report.missing)

    for audit_file in report.files:
        try:
            display_path = str(audit_file.source_file.relative_to(Path.cwd()))
        except ValueError:
            display_path = str(audit_file.source_file)
        row = [_plain(display_path)]
        for platform in report.platforms:
            if platform in audit_file.published_on:
                row.append("[green]✓[/green]")
            elif not audit_file.canonical_url:
                row.append("[dim]-[/dim]")
            else:
                row.append("[red]✗[/red]")
        table.add_row(*row)

    # JSON output mode for audit
    if json_output and not publish:
        actionable_items_json = []
        for item in missing_items:
            actionable_items_json.append({
                "file": str(item.source_file),
                "canonical_url": item.canonical_url,
                "platform": item.platform,
                "title": item.title,
                "status": "missing",
                "action_needed": "publish",
            })
        output = {
            "command": "audit",
            "path": path,
            "files_scanned": len(files),
            "platforms_checked": check_platforms,
            "actionable": actionable_items_json,
            "summary": {
                "up_to_date": uptodate_count,
                "missing": len(missing_items),
            },
        }
        print(json_module.dumps(output, indent=2))
        return

    if not json_output:
        console.print(table)

        # Legend
        console.print("[dim]Legend: ✓ published  ✗ missing  - no canonical URL[/dim]")

        # Summary
        total_pairs = len(files) * len(check_platforms)
        console.print("\n[bold]Summary:[/bold]")
        console.print(f"  Files: {len(files)}")
        console.print(f"  Platforms: {len(check_platforms)}")
        console.print(f"  [dim]Total file-platform pairs: {total_pairs}[/dim]")
        console.print(f"  Published: [green]{uptodate_count}[/green]")
        console.print(f"  Missing: [red]{len(missing_items)}[/red]")

    actionable_count = len(missing_items)
    if actionable_count == 0:
        if json_output:
            print(json_module.dumps({
                "command": "audit", "mode": "publish", "results": [],
                "summary": {"succeeded": 0, "failed": 0},
            }))
        else:
            console.print("\n[green]All content is up-to-date![/green]")
        return

    if not publish and not dry_run:
        console.print("\n[dim]Use --publish to publish missing content.[/dim]")
        console.print("[dim]Use --publish --dry-run to preview what would be published.[/dim]")
        return

    actionable_items = list(missing_items)

    # Apply sampling if requested
    if sample is not None and len(actionable_items) > sample:
        actionable_items = random.sample(actionable_items, sample)

    # Apply check filtering if --check is used with --publish
    if run_checks and publish and actionable_items:
        from .checker import check_file
        from .config import get_check_overrides, get_site_base_url

        severity_overrides = get_check_overrides()
        site_base_url = get_site_base_url()

        checked_items = []
        skipped_count = 0
        for item in actionable_items:
            file_path = item.source_file
            platform = item.platform
            report = check_file(
                file_path,
                platforms=[platform],
                severity_overrides=severity_overrides,
                site_base_url=site_base_url,
            )
            if report.has_errors:
                skipped_count += 1
                if not silent:
                    error_msgs = [r.message for r in report.results if r.severity == "error"]
                    console.print(
                        f"  [yellow]Skipping {_plain(file_path.name)}"
                        f" → {_plain(platform)}: {_plain(error_msgs[0])}[/yellow]"
                    )
            else:
                checked_items.append(item)

        if skipped_count and not silent:
            suffix = 's' if skipped_count != 1 else ''
            console.print(
                f"[yellow]Skipped {skipped_count}"
                f" item{suffix} due to check failures[/yellow]"
            )
        actionable_items = checked_items

    if not silent:
        _print_publish_notices(actionable_items)

    # Dry run mode - show what would be published without doing it
    if dry_run:
        console.print("\n[bold]Dry Run Preview[/bold]")
        console.print("[dim]No changes will be made[/dim]\n")

        if not actionable_items:
            console.print("[green]Nothing to publish - all content is up-to-date![/green]")
            return

        preview_table = Table(title="Would Process")
        preview_table.add_column("Action", style="cyan", width=8)
        preview_table.add_column("Title", style="green")
        preview_table.add_column("Platform", style="blue")
        preview_table.add_column("Body", justify="right")
        preview_table.add_column("Notes", style="dim")

        for item in actionable_items:
            file_path, platform, title = item.source_file, item.platform, item.title
            try:
                article = parse_markdown_file(str(file_path))
                body_len = len(article.body)

                # Check for content length issues
                platform_cls = get_platform(platform)
                max_len = platform_cls.max_content_length
                if max_len and body_len > max_len:
                    notes = f"[yellow]⚠ Exceeds {max_len} char limit - needs --rewrite[/yellow]"
                else:
                    notes = ""

                action_label = "[green]NEW[/green]"
                preview_table.add_row(
                    action_label,
                    _plain(title[:40]) + ("..." if len(title) > 40 else ""),
                    platform,
                    f"{body_len:,}",
                    notes,
                )
            except Exception as e:
                preview_table.add_row(
                    "PUBLISH",
                    _plain(title[:40]),
                    _plain(platform),
                    "?",
                    f"[red]Error: {_plain(e)}[/red]",
                )

        console.print(preview_table)

        new_count, update_count = len(actionable_items), 0
        console.print(f"\n[bold]Would process:[/bold] {new_count} new, {update_count} updates")
        console.print("\n[dim]Run without --dry-run to actually publish.[/dim]")
        return

    # Publish selected missing items.
    console.print()

    if yes:
        # Do all without prompting
        selected_items = actionable_items
    else:
        # Interactive checkbox selection
        import questionary

        choices = [
            questionary.Choice(
                title=(
                    f"{item.title[:40]}{'...' if len(item.title) > 40 else ''}"
                    f" → {item.platform} [NEW]"
                ),
                value=item,
                checked=True,
            )
            for item in actionable_items
        ]

        selected_items = questionary.checkbox(
            "Select items to publish/update (space to toggle, enter to confirm):",
            choices=choices,
        ).ask()

        if selected_items is None:
            console.print("[dim]Cancelled.[/dim]")
            return

        if not selected_items:
            console.print("[dim]No items selected.[/dim]")
            return

    # All actionable audit items are new publications.
    new_count, update_count = len(selected_items), 0
    if not silent:
        total = len(selected_items)
        console.print(
            f"\n[bold]Processing {total} item(s)"
            f" ({new_count} new, {update_count} updates)...[/bold]\n"
        )

    success_count = 0
    fail_count = 0
    publish_results = []  # For JSON output

    for item in selected_items:
        file_path, platform = item.source_file, item.platform
        label = f"{_plain(item.title[:30])} → {_plain(platform)}"
        article = parse_markdown_file(str(file_path))
        api_key = get_api_key(platform)

        if not api_key:
            if not silent:
                hint = f"crier config set {platform}.api_key YOUR_KEY"
                if platform in PLATFORMS:
                    api_url = getattr(PLATFORMS[platform], 'api_key_url', None)
                    if api_url:
                        hint = f"Get key: {api_url}"
                console.print(f"[red]✗ {label}: Not configured[/red]")
                console.print(f"  [dim]{_plain(hint)}[/dim]")
            publish_results.append({
                "file": str(file_path),
                "platform": platform,
                "success": False,
                "error": "Not configured",
                "action": "publish",
            })
            fail_count += 1
            continue

        if not article.canonical_url:
            if not silent:
                console.print(
                    f"[yellow]⚠ {_plain(item.title[:30])}: Missing canonical_url[/yellow]"
                )
                console.print("  [dim]Add canonical_url to front matter or set site_base_url[/dim]")
            publish_results.append({
                "file": str(file_path),
                "platform": platform,
                "success": False,
                "error": "Missing canonical_url",
                "action": "publish",
            })
            fail_count += 1
            continue

        try:
            from .publishing import PublishRequest, RewriteOptions, publish_and_record

            if not silent:
                console.print(f"[dim]Publishing {label}...[/dim]")
            outcome = publish_and_record(PublishRequest(
                file_path, platform, rewrite=RewriteOptions(
                    auto=auto_rewrite, provider=llm_provider,
                    retry_count=auto_rewrite_retry, truncate=auto_rewrite_truncate)),
                source_article=article, silent=silent, console=console)
            result = outcome

            if result.success:
                if not silent:
                    console.print(f"[green]✓ {label} (published)[/green]")
                publish_results.append({
                    "file": str(file_path),
                    "platform": platform,
                    "success": True,
                    "action": "publish",
                    "article_id": result.article_id,
                    "url": result.url,
                })
                success_count += 1
            else:
                if not silent:
                    console.print(f"[red]✗ {label}: {_plain(result.error)}[/red]")
                publish_results.append({
                    "file": str(file_path),
                    "platform": platform,
                    "success": False,
                    "error": result.error,
                    "remote_published": outcome.remote_success,
                    "article_id": result.article_id,
                    "url": result.url,
                    "action": "publish",
                })
                fail_count += 1

        except Exception as e:
            if not silent:
                console.print(f"[red]✗ {label}: {_plain(e)}[/red]")
            publish_results.append({
                "file": str(file_path),
                "platform": platform,
                "success": False,
                "error": str(e),
                "action": "publish",
            })
            fail_count += 1

    # Final output
    if json_output:
        output = {
            "command": "audit",
            "mode": "publish",
            "results": publish_results,
            "summary": {
                "succeeded": success_count,
                "failed": fail_count,
            },
        }
        print(json_module.dumps(output, indent=2))
    else:
        console.print()
        if fail_count == 0:
            console.print(f"[green]All {success_count} operation(s) succeeded![/green]")
        else:
            console.print(f"[yellow]{success_count} succeeded, {fail_count} failed.[/yellow]")

    # Exit codes: 0=success, 1=all failed, 2=partial failure
    if fail_count > 0 and success_count == 0:
        raise SystemExit(1)
    elif fail_count > 0:
        raise SystemExit(2)


@cli.command()
@click.argument("path", type=click.Path(exists=True), required=False)
@click.option("--tag", "-T", "tag_filter", multiple=True,
              help="Only include content with these tags (case-insensitive, OR logic)")
@click.option("--since", "since_date", default=None,
              help="Only include content from this date (e.g., 1w, 7d, 2025-01-01)")
@click.option("--until", "until_date", default=None,
              help="Only include content until this date (e.g., 1w, 7d, 2025-01-01)")
@click.option("--date-source", "date_source", type=click.Choice(["frontmatter", "mtime"]),
              default="frontmatter",
              help="Date source for --since/--until: frontmatter (default) or file mtime")
@click.option("--sample", type=int, default=None,
              help="Randomly sample N items")
@click.option("--json", "json_output", is_flag=True,
              help="Output results as JSON")
@click.option("--quiet", "-q", is_flag=True,
              help="Suppress non-essential output (for scripting)")
@click.option("--verbose", "-v", is_flag=True,
              help="Show all tags and descriptions")
def search(
    path: str | None, tag_filter: tuple[str, ...],
    since_date: str | None, until_date: str | None, date_source: str,
    sample: int | None, json_output: bool,
    quiet: bool, verbose: bool,
):
    """Search and list content files with metadata.

    PATH can be a file or directory. If not provided, uses configured content_paths.

    Filters:
    --tag: Filter by tags (case-insensitive, multiple tags use OR logic).
    --since/--until: Filter by date.
    --sample N: Randomly select N items.

    Use --json for machine-readable output.
    """
    import json as json_module

    # Silent mode: suppress non-essential output
    silent = quiet or json_output

    # Find content files
    files = _find_content_files(path)

    # Apply date filtering
    if since_date or until_date:
        since_dt = _parse_date_filter(since_date) if since_date else None
        until_dt = _parse_date_filter(until_date) if until_date else None
        files = _filter_files_by_date(files, since_dt, until_dt,
                                      use_mtime=(date_source == "mtime"))

    # Apply tag filtering
    if tag_filter:
        filter_tags = {t.lower().strip() for t in tag_filter}
        filtered_files = []
        for f in files:
            content_tags = _get_content_tags(f)
            # OR logic: include if any tag matches
            if any(tag in filter_tags for tag in content_tags):
                filtered_files.append(f)
        files = filtered_files

    # Apply sampling
    if sample and len(files) > sample:
        files = random.sample(files, sample)

    if not files:
        if json_output:
            print(json_module.dumps({"results": [], "count": 0}))
        elif not silent:
            if path:
                console.print(f"[yellow]No content files found in {path}[/yellow]")
            else:
                console.print("[yellow]No content files found[/yellow]")
        return

    # Collect metadata for each file
    results = []
    for f in files:
        try:
            article = parse_markdown_file(str(f))
            if article and article.title:
                content_date = _get_content_date(f)
                results.append({
                    "file": str(f),
                    "title": article.title,
                    "date": content_date.isoformat() if content_date else None,
                    "tags": _get_content_tags(f),
                    "words": len(article.body.split()) if article.body else 0,
                    "description": article.description,
                })
        except Exception:
            # Skip files that can't be parsed
            pass

    if json_output:
        print(json_module.dumps({"results": results, "count": len(results)}, indent=2))
    else:
        # Rich table output
        table = Table(title=f"Content ({len(results)} files)")
        table.add_column("File", style="cyan", max_width=40, overflow="ellipsis")
        table.add_column("Title", style="green", max_width=30, overflow="ellipsis")
        table.add_column("Date", style="yellow", width=10)
        if verbose:
            table.add_column("Tags", style="blue", max_width=40)
            table.add_column("Words", style="dim", justify="right", width=6)
            table.add_column("Description", style="dim", max_width=30, overflow="ellipsis")
        else:
            table.add_column("Tags", style="blue", max_width=20, overflow="ellipsis")
            table.add_column("Words", style="dim", justify="right", width=6)

        for r in results:
            date_str = r["date"][:10] if r["date"] else "-"

            tags = r["tags"]
            if verbose:
                tags_str = ", ".join(tags) if tags else "-"
            else:
                tags_str = ", ".join(tags[:3])
                if len(tags) > 3:
                    tags_str += f" (+{len(tags) - 3})"

            if verbose:
                table.add_row(
                    str(r["file"]),
                    r["title"],
                    date_str,
                    tags_str,
                    str(r["words"]),
                    r.get("description", "-") or "-",
                )
            else:
                table.add_row(
                    str(r["file"]),
                    r["title"],
                    date_str,
                    tags_str,
                    str(r["words"]),
                )
        console.print(table)


@cli.command()
@click.argument("files", nargs=-1, type=click.Path(exists=True))
@click.option("--to", "-t", "platform_args", multiple=True,
              help="Check against specific platform(s)")
@click.option("--all", "-a", "check_all", is_flag=True,
              help="Check all content files")
@click.option("--json", "json_output", is_flag=True,
              help="Output results as JSON")
@click.option("--strict", is_flag=True,
              help="Treat warnings as errors")
@click.option("--check-links", is_flag=True,
              help="Also check external links (slow)")
def check(files: tuple[str, ...], platform_args: tuple[str, ...], check_all: bool,
          json_output: bool, strict: bool, check_links: bool):
    """Validate content before publishing.

    Checks front matter, content, and platform-specific requirements.

    \b
    Examples:
      crier check article.md
      crier check article.md --to bluesky --to devto
      crier check --all --strict
      crier check article.md --json
      crier check article.md --check-links
    """
    import json as json_module
    import sys

    from .checker import CheckReport, check_file
    from .config import get_check_overrides, get_site_base_url

    # Determine which files to check
    if check_all:
        file_paths = _find_content_files()
        if not file_paths:
            if json_output:
                click.echo(json_module.dumps({"error": "No content files found"}))
            else:
                console.print("[yellow]No content files found.[/yellow]")
            sys.exit(1)
    elif files:
        file_paths = [Path(f) for f in files]
    else:
        click.echo("Error: Provide file(s) or use --all to check all content.")
        sys.exit(1)

    # Load config
    severity_overrides = get_check_overrides()
    site_base_url = get_site_base_url()

    platforms = list(platform_args) if platform_args else None

    # Run checks
    reports: list[CheckReport] = []
    for fp in file_paths:
        report = check_file(
            fp,
            platforms=platforms,
            severity_overrides=severity_overrides,
            site_base_url=site_base_url,
            check_links=check_links,
        )
        if strict:
            report = report.with_elevated_warnings()
        reports.append(report)

    # Output
    if json_output:
        output = {
            "reports": [
                {
                    "file": r.file,
                    "passed": r.passed,
                    "results": [
                        {
                            "severity": cr.severity,
                            "check": cr.check_name,
                            "message": cr.message,
                            **({"line": cr.line} if cr.line else {}),
                            **({"platform": cr.platform} if cr.platform else {}),
                        }
                        for cr in r.results
                    ],
                }
                for r in reports
            ],
            "summary": {
                "files": len(reports),
                "passed": sum(1 for r in reports if r.passed),
                "failed": sum(1 for r in reports if not r.passed),
            },
        }
        click.echo(json_module.dumps(output, indent=2))
    else:
        for report in reports:
            if not report.results:
                console.print(f"\n[green]✓[/green] {report.file}")
                continue

            console.print(f"\n{report.file}")
            for result in report.results:
                line_info = f":{result.line}" if result.line else ""
                platform_info = f" [{result.platform}]" if result.platform else ""
                label = _severity_label(result.severity, padded=True)
                name = f"{result.check_name:<24}"
                msg = f"{result.message}{line_info}{platform_info}"
                console.print(f"  {label} {name} {msg}")

        # Summary
        total_errors = sum(1 for r in reports for cr in r.results if cr.severity == "error")
        total_warnings = sum(1 for r in reports for cr in r.results if cr.severity == "warning")
        total_info = sum(1 for r in reports for cr in r.results if cr.severity == "info")

        parts = []
        if total_errors:
            parts.append(f"[red]{total_errors} error{'s' if total_errors != 1 else ''}[/red]")
        if total_warnings:
            s = 's' if total_warnings != 1 else ''
            parts.append(f"[yellow]{total_warnings} warning{s}[/yellow]")
        if total_info:
            parts.append(f"[blue]{total_info} info[/blue]")

        if parts:
            console.print(f"\n{', '.join(parts)}")
        else:
            s = 's' if len(reports) != 1 else ''
            console.print(f"\n[green]All {len(reports)} file{s} passed.[/green]")

    # Exit code
    any_errors = any(not r.passed for r in reports)
    all_failed = all(not r.passed for r in reports) if reports else False

    if not any_errors:
        sys.exit(0)
    elif all_failed or len(reports) == 1:
        sys.exit(1)
    else:
        sys.exit(2)  # Partial failure


def _print_schedule_problems(problems: dict[str, str]) -> None:
    """Say now which scheduled rewrites would fail when their time comes."""
    for platform_name, problem in problems.items():
        console.print(f"  [red]✗ {_plain(platform_name)} would fail: {_plain(problem)}[/red]")


def _print_publish_notices(items: list[AuditItem]) -> None:
    """Print each pre-publish notice once, with the number of files it concerns."""
    from .checker import check_file, publish_notices
    from .config import get_check_overrides, get_site_base_url

    # Short-form platforms get a rewrite, so the body's links and title do not matter.
    platforms: dict[Path, list[str]] = {}
    for item in items:
        if not is_short_form_platform(item.platform):
            platforms.setdefault(item.source_file, []).append(item.platform)
    counts: dict[str, int] = {}
    for file_path, targets in platforms.items():
        report = check_file(file_path, targets, get_check_overrides(), get_site_base_url())
        for notice in publish_notices(report):
            counts[notice] = counts.get(notice, 0) + 1
    for notice, count in counts.items():
        console.print(
            f"  [yellow]•[/yellow] {_plain(notice)} ({count} file{'s' if count != 1 else ''})"
        )


def _find_record(file: str) -> tuple[str, dict[str, Any]] | None:
    """Find the registry entry for a content file, as (key, entry)."""
    try:
        slug = find_tracked_article(parse_markdown_file(file), file)
    except Exception:  # noqa: BLE001 — an unreadable file has no address to look for
        slug = None
    tracked = get_article(slug) if slug is not None else None
    by_path = get_article_by_file(Path(file).resolve())
    # A file used again for another article can have several entries.
    if tracked and (not by_path or tracked["source_file"] == by_path[1]["source_file"]):
        return tracked["canonical_url"] or slug, tracked
    # Earlier versions stored some paths as they were typed.
    return by_path or get_article_by_file(file)


@cli.command()
@click.argument("file", type=click.Path(exists=True), required=False)
@click.option("--all", "-a", "show_all", is_flag=True, hidden=True,
              help="(deprecated) Show all tracked posts")
@click.option("--verbose", "-v", is_flag=True, help="Show article IDs, rewrite info, and all platforms")
def status(file: str | None, show_all: bool, verbose: bool):
    """Show publication status for a file or all tracked posts.

    Without arguments, shows all tracked posts.
    With a FILE argument, shows detailed status for that file.
    """
    if file:
        # Show status for a specific file
        result = _find_record(file)

        if not result:
            console.print(f"[yellow]No publication record found for {file}[/yellow]")
            console.print("[dim]This file hasn't been published with crier yet.[/dim]")
            return

        canonical_url, article_data = result

        console.print(f"\n[bold]Publication Status: {article_data.get('title', file)}[/bold]")
        console.print(f"[dim]Canonical: {canonical_url}[/dim]")

        console.print()

        table = Table(title="Publications")
        table.add_column("Platform", style="cyan")
        table.add_column("Status")
        table.add_column("URL")
        table.add_column("Published")
        if verbose:
            table.add_column("Article ID", style="dim")
            table.add_column("Rewritten", style="yellow")

        publications = article_data.get("platforms", {})

        # Show all platforms, marking which are published
        for platform_name in PLATFORMS:
            if platform_name in publications:
                pub = publications[platform_name]
                row = [
                    platform_name,
                    "[green]✓ Published[/green]",
                    pub.get("url") or "[dim]no url[/dim]",
                    pub.get("published_at", "")[:10] if pub.get("published_at") else "",
                ]
                if verbose:
                    row.append(pub.get("id") or "[dim]-[/dim]")
                    rewritten = "Yes" if pub.get("rewritten") else ""
                    if pub.get("rewrite_author"):
                        rewritten = pub.get("rewrite_author")
                    row.append(rewritten or "[dim]-[/dim]")
                table.add_row(*row)
            else:
                api_key = get_api_key(platform_name)
                if api_key:
                    row = [
                        platform_name,
                        "[yellow]○ Not published[/yellow]",
                        "",
                        "",
                    ]
                    if verbose:
                        row.extend(["", ""])
                    table.add_row(*row)
                elif verbose:
                    # Only show unconfigured platforms in verbose mode
                    table.add_row(
                        platform_name,
                        "[dim]- Not configured[/dim]",
                        "",
                        "",
                        "",
                        "",
                    )

        console.print(table)

    else:
        # Show all tracked posts (registry v2: keyed by canonical_url)
        all_articles = get_all_articles()

        if not all_articles:
            console.print("[yellow]No posts tracked yet.[/yellow]")
            console.print("[dim]Publish a file to start tracking.[/dim]")
            return

        console.print("\n[bold]Tracked Posts[/bold]")
        console.print(f"[dim]Registry: {get_registry_path()}[/dim]\n")

        table = Table(title=f"All Tracked Posts ({len(all_articles)})")
        table.add_column("Source File", style="cyan")
        table.add_column("Title")
        table.add_column("Platforms")
        if verbose:
            table.add_column("Canonical URL", style="dim", max_width=35)

        for canonical_url, article_data in all_articles.items():
            platforms = article_data.get("platforms", {})
            platform_list = ", ".join(platforms.keys()) if platforms else "[dim]none[/dim]"

            source_file = article_data.get("source_file")
            if source_file:
                full_path = Path(source_file)
                if full_path.exists():
                    display_file = source_file
                else:
                    display_file = f"{source_file} [dim](missing)[/dim]"
            else:
                display_file = "[dim]unknown[/dim]"

            row = [
                display_file,
                (article_data.get("title") or "")[:35],
                platform_list,
            ]
            if verbose:
                row.append(canonical_url[:35] if canonical_url else "")
            table.add_row(*row)

        console.print(table)


@cli.group()
def skill():
    """Manage Claude Code skill integration (deprecated).

    Use the crier Claude Code plugin instead (queelius-plugins marketplace).
    """
    console.print(
        "[yellow]Warning:[/yellow] The built-in 'crier skill' command is deprecated.\n"
        "Use the crier Claude Code plugin instead "
        "(install from the queelius-plugins marketplace).\n"
    )


@skill.command(name="install")
@click.option("--local", is_flag=True,
              help="Install to .claude/skills/ (repo-local) instead of ~/.claude/skills/")
def skill_install(local: bool):
    """Install or update the crier skill for Claude Code.

    By default, installs to ~/.claude/skills/crier/ (global).
    Use --local to install to .claude/skills/crier/ (repo-local).
    """
    from .skill import get_skill_content, get_skill_path, install, is_installed

    location = "local" if local else "global"
    status = is_installed()
    skill_path = get_skill_path(local)

    # Check if already installed and up-to-date
    already_installed = (local and status["local"]) or (not local and status["global"])
    if already_installed:
        installed_content = skill_path.read_text()
        current_content = get_skill_content()
        if installed_content == current_content:
            console.print(f"[green]Skill already installed and up-to-date ({location}).[/green]")
            console.print(f"[dim]Path: {skill_path}[/dim]")
            return
        # Outdated - will update
        action = "Updated"
    else:
        action = "Installed"

    path = install(local=local)
    console.print(f"[green]✓ {action} crier skill ({location})[/green]")
    console.print(f"[dim]Path: {path}[/dim]")


@skill.command(name="uninstall")
@click.option("--local", is_flag=True,
              help="Uninstall from .claude/skills/ instead of ~/.claude/skills/")
def skill_uninstall(local: bool):
    """Uninstall the crier skill from Claude Code."""
    from .skill import uninstall

    location = "local" if local else "global"

    if uninstall(local=local):
        console.print(f"[green]✓ Uninstalled crier skill ({location})[/green]")
    else:
        console.print(f"[yellow]Skill not installed ({location}).[/yellow]")


@skill.command(name="status")
def skill_status():
    """Check if the crier skill is installed and up-to-date."""
    from .skill import get_skill_content, get_skill_path, is_installed

    status = is_installed()
    current_content = get_skill_content()
    needs_update = []

    console.print("\n[bold]Claude Code Skill Status[/bold]\n")

    # Check global
    global_path = get_skill_path(local=False)
    if status["global"]:
        installed_content = global_path.read_text()
        if installed_content == current_content:
            global_status = "[green]installed (up-to-date)[/green]"
        else:
            global_status = "[yellow]installed (outdated)[/yellow]"
            needs_update.append("global")
    else:
        global_status = "[dim]not installed[/dim]"
    console.print(f"  Global: {global_path}")
    console.print(f"          {global_status}")

    console.print()

    # Check local
    local_path = get_skill_path(local=True)
    if status["local"]:
        installed_content = local_path.read_text()
        if installed_content == current_content:
            local_status = "[green]installed (up-to-date)[/green]"
        else:
            local_status = "[yellow]installed (outdated)[/yellow]"
            needs_update.append("local")
    else:
        local_status = "[dim]not installed[/dim]"
    console.print(f"  Local:  {local_path}")
    console.print(f"          {local_status}")

    # Show hints
    if not status["global"] and not status["local"]:
        console.print("\n[dim]Install with: crier skill install[/dim]")
    elif needs_update:
        console.print()
        for location in needs_update:
            flag = " --local" if location == "local" else ""
            console.print(
                f"[yellow]Update {location} skill with:"
                f" crier skill install{flag}[/yellow]"
            )


@skill.command(name="show")
def skill_show():
    """Display the skill content."""
    from .skill import get_skill_content

    console.print(get_skill_content())


@cli.command()
@click.argument("file", type=click.Path(exists=True))
@click.option("--platform", "-t", "platform_name", required=True,
              help="Platform to register publication for")
@click.option("--url", "-u", default=None,
              help="URL of the published article (optional)")
@click.option("--id", "article_id", default=None,
              help="Platform-specific article ID (optional)")
@click.option("--yes", "-y", is_flag=True,
              help="Overwrite existing entry without prompting")
def register(file: str, platform_name: str, url: str | None, article_id: str | None, yes: bool):
    """Manually register a file as published to a platform.

    Use this when you've published content outside of crier and want to
    track it in the registry, or to fix registry entries.

    Example:
        crier register article.md --platform medium --url https://medium.com/@user/article
    """
    article = parse_markdown_file(file)

    if not article.canonical_url:
        console.print("[red]Error: Missing canonical_url in front matter[/red]")
        console.print()
        console.print("[dim]Fix: Add to your file's YAML front matter:[/dim]")
        console.print("[dim]  canonical_url: https://yoursite.com/path/to/article/[/dim]")
        console.print()
        console.print("[dim]Or set site_base_url for auto-inference:[/dim]")
        console.print("[dim]  crier config set site_base_url https://yoursite.com[/dim]")
        return

    # Check if already registered
    tracked = find_tracked_article(article, file)
    if tracked is not None and is_published(tracked, platform_name):
        console.print(f"[yellow]Already registered to {platform_name}.[/yellow]")
        if not yes and not click.confirm("Overwrite existing entry?", default=False):
            return

    record_publication(
        canonical_url=article.canonical_url,
        platform=platform_name,
        article_id=article_id or "manual",
        url=url,
        title=article.title,
        source_file=Path(file).resolve(),
        typed_path=file,
        earlier_url=article.earlier_url,
    )

    console.print(f"[green]✓ Registered {file} as published to {platform_name}[/green]")
    if url:
        console.print(f"[dim]URL: {url}[/dim]")


@cli.command()
@click.argument("file", type=click.Path(exists=True))
@click.option("--platform", "-t", "platform_name", required=True,
              help="Platform to unregister from")
def unregister(file: str, platform_name: str):
    """Remove a publication record from the registry.

    Use this when a publication was recorded incorrectly or you've
    deleted the post from the platform.

    Example:
        crier unregister article.md --platform medium
    """
    article = parse_markdown_file(file)

    tracked = find_tracked_article(article, file)
    if not article.canonical_url and tracked is None:
        console.print("[red]Error: Missing canonical_url in front matter[/red]")
        console.print("[dim]This file is not tracked in the registry.[/dim]")
        return

    if tracked is None or not is_published(tracked, platform_name):
        console.print(f"[yellow]Not registered to {platform_name}.[/yellow]")
        return

    if remove_publication(tracked, platform_name):
        console.print(f"[green]✓ Unregistered {file} from {platform_name}[/green]")
    else:
        console.print("[red]Failed to unregister.[/red]")


@cli.command()
@click.argument("file", type=click.Path())
@click.option("--url", "-u", default=None,
              help="Canonical URL to link to. If omitted, extracted from file front matter.")
def link(file: str, url: str | None):
    """Link a content file to a registry entry.

    Updates the source_file (and section, title) for an existing
    registry entry, or creates a new entry if the canonical URL is not yet tracked.

    This is useful when content was cross-posted using temp files and the registry
    recorded the temp path instead of the real content file.

    \b
    Examples:
        # Link file to an existing entry by canonical URL
        crier link content/post/2026-02-13-pagevault/index.md --url https://metafunctor.com/post/2026-02-13-pagevault/

        # Create/update entry using canonical_url from front matter
        crier link content/post/2026-02-13-pagevault/index.md
    """
    file_path = Path(file)

    if not file_path.exists():
        console.print(f"[red]Error: File not found: {file}[/red]")
        raise SystemExit(1)

    article = parse_markdown_file(file)
    title = article.title

    if not url:
        url = get_recorded_address(article.canonical_url, article.earlier_url)
        if not url:
            console.print("[red]Error: No canonical URL provided and none found in front matter.[/red]")
            console.print()
            console.print("[dim]Provide --url or add canonical_url to your file's YAML front matter.[/dim]")
            raise SystemExit(1)

    from .registry import find_slug, get_or_create_slug, update_article_metadata

    # Check if entry already exists
    existing_slug = find_slug(canonical_url=url)
    is_update = existing_slug is not None

    if is_update:
        existing = get_article(url) or {}
        old_source = existing.get("source_file")
    else:
        old_source = None

    section = infer_section(str(file_path))
    # Store the full path: a relative one could later name another article's file.
    source_file = str(file_path.resolve())
    slug = get_or_create_slug(
        title=title or "untitled",
        canonical_url=url,
        source_file=source_file,
        typed_path=file_path,
    )

    update_article_metadata(
        slug,
        title=title, source_file=source_file, section=section,
    )

    if is_update:
        console.print(f"[green]Linked {file} to existing entry.[/green]")
        console.print(f"  [dim]URL:[/dim]     {url}")
        if old_source and old_source not in (str(file_path), source_file):
            console.print(f"  [dim]Old file:[/dim] {old_source}")
        console.print(f"  [dim]New file:[/dim] {file_path}")
        console.print(f"  [dim]Slug:[/dim]    {slug}")
        if section:
            console.print(f"  [dim]Section:[/dim]  {section}")
    else:
        console.print(f"[green]Created new registry entry for {file}.[/green]")
        console.print(f"  [dim]URL:[/dim]     {url}")
        console.print(f"  [dim]File:[/dim]    {file_path}")
        console.print(f"  [dim]Slug:[/dim]    {slug}")
        if title:
            console.print(f"  [dim]Title:[/dim]   {title}")
        if section:
            console.print(f"  [dim]Section:[/dim]  {section}")


@cli.group()
def schedule():
    """Manage scheduled posts."""
    pass


@schedule.command(name="list")
@click.option("--status", "-s", type=click.Choice(["pending", "published", "failed", "cancelled"]),
              help="Filter by status (default: all)")
@click.option("--json", "json_output", is_flag=True,
              help="Output results as JSON")
def schedule_list(status: str | None, json_output: bool):
    """List scheduled posts.

    Shows all scheduled posts, optionally filtered by status.
    """
    import json as json_module

    from .scheduler import list_scheduled_posts

    posts = list_scheduled_posts(status=status)

    if json_output:
        output = {
            "command": "schedule list",
            "posts": [p.to_dict() for p in posts],
            "count": len(posts),
        }
        print(json_module.dumps(output, indent=2, default=str))
        return

    if not posts:
        console.print("[dim]No scheduled posts.[/dim]")
        return

    table = Table(title="Scheduled Posts")
    table.add_column("ID", style="cyan")
    table.add_column("File", style="green")
    table.add_column("Platform", style="blue")
    table.add_column("Scheduled", style="yellow")
    table.add_column("Status")

    for post in posts:
        # Format scheduled time nicely (with zone, matching `schedule show`)
        local_time = post.scheduled_time.astimezone()
        time_str = local_time.strftime("%Y-%m-%d %H:%M %Z")

        # Format status
        status_display = {
            "pending": "[yellow]pending[/yellow]",
            "published": "[green]published[/green]",
            "failed": "[red]failed[/red]",
            "cancelled": "[dim]cancelled[/dim]",
        }.get(post.status, post.status)

        platform_display = post.profile if post.profile else post.platform

        table.add_row(
            post.id,
            _plain(Path(post.file_path).name),
            _plain(platform_display),
            time_str,
            status_display,
        )

    console.print(table)


@schedule.command(name="show")
@click.argument("post_id")
@click.option("--json", "json_output", is_flag=True,
              help="Output results as JSON")
def schedule_show(post_id: str, json_output: bool):
    """Show details of a scheduled post."""
    import json as json_module

    from .scheduler import get_scheduled_post

    post = get_scheduled_post(post_id)

    if not post:
        if json_output:
            print(json_module.dumps({"success": False, "error": f"Post {post_id} not found"}))
        else:
            console.print(f"[red]Post {_plain(post_id)} not found.[/red]")
        raise SystemExit(1)

    if json_output:
        print(json_module.dumps({"success": True, "post": post.to_dict()}, indent=2, default=str))
        return

    table = Table(show_header=False, box=None)
    table.add_column("Field", style="cyan")
    table.add_column("Value")

    # Format scheduled time
    local_time = post.scheduled_time.astimezone()

    table.add_row("ID", post.id)
    table.add_row("File", _plain(post.file_path))
    table.add_row("Platform", _plain(post.profile if post.profile else post.platform))
    table.add_row("Scheduled", local_time.strftime("%Y-%m-%d %H:%M %Z"))
    table.add_row("Created", post.created_at.astimezone().strftime("%Y-%m-%d %H:%M %Z"))
    table.add_row("Status", post.status)
    if post.error:
        table.add_row("Error", f"[red]{_plain(post.error)}[/red]")
    if post.rewrite:
        rewrite_display = post.rewrite[:50] + "..." if len(post.rewrite) > 50 else post.rewrite
        table.add_row("Rewrite", _plain(rewrite_display))
    table.add_row("Auto-rewrite", "Yes" if post.auto_rewrite else "No")

    console.print(table)


@schedule.command(name="cancel")
@click.argument("post_id")
@click.option("--json", "json_output", is_flag=True,
              help="Output results as JSON")
def schedule_cancel(post_id: str, json_output: bool):
    """Cancel a scheduled post.

    Only pending posts can be cancelled.
    """
    import json as json_module

    from .scheduler import cancel_scheduled_post, get_scheduled_post

    post = get_scheduled_post(post_id)
    if not post:
        if json_output:
            print(json_module.dumps({"success": False, "error": f"Post {post_id} not found"}))
        else:
            console.print(f"[red]Post {_plain(post_id)} not found.[/red]")
        raise SystemExit(1)

    if post.status != "pending":
        if json_output:
            print(json_module.dumps({
                "success": False,
                "error": f"Post is {post.status}, not pending",
            }))
        else:
            console.print(f"[yellow]Post is {post.status}, cannot cancel.[/yellow]")
        raise SystemExit(1)

    if cancel_scheduled_post(post_id):
        if json_output:
            print(json_module.dumps({"success": True, "cancelled": post_id}))
        else:
            console.print(f"[green]✓ Cancelled scheduled post {post_id}[/green]")
    else:
        if json_output:
            print(json_module.dumps({"success": False, "error": "Failed to cancel"}))
        else:
            console.print("[red]Failed to cancel.[/red]")
        raise SystemExit(1)


@schedule.command(name="run")
@click.option("--dry-run", is_flag=True,
              help="Show what would be published without actually publishing")
@click.option("--json", "json_output", is_flag=True,
              help="Output results as JSON")
def schedule_run(dry_run: bool, json_output: bool):
    """Process due scheduled posts (for cron).

    Publishes all pending posts where scheduled_time <= now.
    This command is designed to be called from cron.

    Example crontab entry (run every 5 minutes):
        */5 * * * * cd /path/to/project && crier schedule run
    """
    import json as json_module

    from .scheduler import get_due_posts
    from .dispatch import dispatch_due_posts

    if dry_run:
        # Preview only: no claim, no mutation
        from .publishing import PublishRequest, RewriteOptions, ThreadOptions, preview_rewrite
        from .scheduler import resolve_scheduled_source

        due_posts = get_due_posts()
        problems = {
            post.id: problem
            for post in due_posts
            if (problem := preview_rewrite(PublishRequest(
                resolve_scheduled_source(post.file_path), post.platform,
                rewrite=RewriteOptions(content=post.rewrite),
                thread=ThreadOptions(post.thread, post.thread_style),
            )))
        }
        if not due_posts:
            if json_output:
                print(json_module.dumps(
                    {"command": "schedule run", "processed": 0, "results": []}
                ))
            else:
                console.print("[dim]No posts due.[/dim]")
            return
        if not json_output:
            console.print("[bold]Dry Run - Due Posts[/bold]\n")
            for post in due_posts:
                console.print(
                    f"  • {_plain(post.file_path)} → {_plain(post.platform)}"
                    f" (scheduled: {post.scheduled_time})"
                )
                if post.id in problems:
                    console.print(f"    [red]✗ would fail: {_plain(problems[post.id])}[/red]")
            console.print(f"\n[dim]{len(due_posts)} post(s) would be published.[/dim]")
        else:
            output = {
                "command": "schedule run",
                "dry_run": True,
                "due": [p.to_dict() for p in due_posts],
                **({"problems": problems} if problems else {}),
            }
            print(json_module.dumps(output, indent=2, default=str))
        return

    results = []
    success_count = 0
    fail_count = 0

    for attempt in dispatch_due_posts(silent=json_output, console=console):
        post, outcome = attempt.post, attempt.outcome
        success, error = attempt.success, attempt.error
        item = {"id": post.id, "success": success, "platform": post.platform}
        if outcome is not None:
            item["url"] = outcome.url
            item["article_id"] = outcome.article_id
            if outcome.thread_ids:
                item["thread_ids"] = outcome.thread_ids
            if outcome.recording_error:
                item["remote_published"] = outcome.remote_success
        if error:
            item["error"] = error
        results.append(item)
        if success:
            success_count += 1
        else:
            fail_count += 1
        if not json_output:
            if success:
                console.print(
                    f"[green]✓[/green] {post.id}: Published to {_plain(post.platform)}"
                )
            else:
                console.print(f"[red]✗[/red] {post.id}: {_plain(error)}")

    if not results:
        if json_output:
            print(json_module.dumps({"command": "schedule run", "processed": 0, "results": []}))
        else:
            console.print("[dim]No posts due.[/dim]")
        return

    if json_output:
        output = {
            "command": "schedule run",
            "processed": len(results),
            "results": results,
            "summary": {"succeeded": success_count, "failed": fail_count},
        }
        print(json_module.dumps(output, indent=2, default=str))
    else:
        console.print(f"\n[bold]Processed {len(results)} scheduled post(s):[/bold]")
        console.print(f"  Succeeded: [green]{success_count}[/green]")
        console.print(f"  Failed: [red]{fail_count}[/red]")

    # Exit code
    if fail_count > 0:
        if success_count > 0:
            raise SystemExit(2)  # Partial failure
        raise SystemExit(1)


@cli.group()
def campaign():
    """Manage manifest-driven bulk-publish campaigns."""
    pass


@campaign.command(name="plan")
@click.argument("name")
@click.argument("path", required=False)
@click.option("--to", "platform_args", multiple=True,
              help="Target platform(s). Default: configured API platforms.")
@click.option("--profile", "-p", "profile_name", default=None,
              help="Use a platform profile for the targets.")
@click.option("--json", "json_output", is_flag=True, help="Output as JSON.")
def campaign_plan(name, path, platform_args, profile_name, json_output):
    """Generate a campaign manifest of missing (post x platform) cells.

    Scans content, checks the registry, and writes a YAML manifest listing each
    platform every post is not yet published to. Short-form cells get an empty
    rewrite field to fill in before running.
    """
    import json as json_module

    from .campaign import campaign_path, plan_campaign

    platforms = list(platform_args) if platform_args else None
    if profile_name and not platforms:
        prof = get_profile(profile_name)
        if prof is None:
            console.print(f"[red]Unknown profile: {_plain(profile_name)}[/red]")
            raise SystemExit(1)
        platforms = prof

    manifest = plan_campaign(name, path=path, platforms=platforms)
    n_posts = len(manifest["posts"])
    n_cells = sum(len(p["targets"]) for p in manifest["posts"])
    n_rewrites = sum(
        1
        for p in manifest["posts"]
        for c in p["targets"].values()
        if "rewrite" in c
    )
    path_str = str(campaign_path(name))

    if json_output:
        print(json_module.dumps({
            "command": "campaign plan",
            "name": name,
            "manifest": path_str,
            "posts": n_posts,
            "cells": n_cells,
            "needs_rewrite": n_rewrites,
        }, indent=2))
        return

    console.print(
        f"[green]Planned campaign '{_plain(name)}'[/green]: "
        f"{n_posts} posts, {n_cells} cells ({n_rewrites} need rewrites)"
    )
    console.print(f"[dim]Manifest: {_plain(path_str)}[/dim]")
    if n_rewrites:
        console.print(
            f"[dim]Fill the empty rewrite fields, then: "
            f"crier campaign run {_plain(name)} --apply[/dim]"
        )
    elif n_cells:
        console.print(f"[dim]Then: crier campaign run {_plain(name)} --apply[/dim]")


@campaign.command(name="run")
@click.argument("name")
@click.option("--apply", "apply_changes", is_flag=True,
              help="Publish pending cells. Default is a dry-run preview.")
@click.option("--max", "max_cells", type=int, default=None,
              help="Publish at most N cells this run (drip pacing). Leaves the "
                   "rest for the next run. Resumable.")
@click.option("--json", "json_output", is_flag=True, help="Output as JSON.")
def campaign_run(name, apply_changes, max_cells, json_output):
    """Run (or preview) a campaign: publish each pending cell.

    Dry-run by default (shows what would publish). Pass --apply to execute.
    Resumable: already-published cells are skipped. Use --max N to drip a large
    backlog gradually (publish N per run, the rest on later runs).
    """
    import json as json_module

    from .campaign import run_campaign

    summary = run_campaign(name, apply=apply_changes, max_cells=max_cells)

    if summary.error:
        if json_output:
            print(json_module.dumps(
                {"command": "campaign run", "error": summary.error}
            ))
        else:
            console.print(f"[red]{_plain(summary.error)}[/red]")
        raise SystemExit(1)

    if json_output:
        print(json_module.dumps({
            "command": "campaign run",
            "name": name,
            "applied": summary.applied,
            "published": summary.published,
            "failed": summary.failed,
            "skipped": summary.skipped,
            "needs_rewrite": summary.needs_rewrite,
            "pending": summary.pending,
            "problems": summary.problems,
        }, indent=2))
    elif apply_changes:
        console.print(
            f"[green]Campaign '{_plain(name)}': published {summary.published}, "
            f"failed {summary.failed}, skipped {summary.skipped}, "
            f"needs-rewrite {summary.needs_rewrite}.[/green]"
        )
    else:
        console.print(
            f"[bold]Dry run '{_plain(name)}'[/bold]: {summary.pending} would publish, "
            f"{summary.needs_rewrite} need rewrites, "
            f"{summary.skipped} already done."
        )
        if summary.needs_rewrite:
            console.print(
                "[yellow]Fill empty rewrite fields in the manifest "
                "before --apply.[/yellow]"
            )
        for problem in summary.problems:
            console.print(f"[red]✗ Would fail: {_plain(problem)}[/red]")
        console.print("[dim]Run with --apply to publish.[/dim]")

    if summary.failed > 0:
        raise SystemExit(2 if summary.published > 0 else 1)


@cli.command()
@click.argument("file", type=click.Path(exists=True))
@click.option("--from", "-f", "platform_args", multiple=True,
              help="Platform(s) to delete from (can specify multiple)")
@click.option("--all", "-a", "delete_all", is_flag=True,
              help="Delete from all platforms where published")
@click.option("--yes", "-y", is_flag=True,
              help="Skip confirmation prompt")
@click.option("--dry-run", is_flag=True,
              help="Preview what would be deleted without actually deleting")
@click.option("--batch", is_flag=True,
              help="Non-interactive batch mode (implies --yes, outputs JSON)")
@click.option("--json", "json_output", is_flag=True,
              help="Output results as JSON")
def delete(file: str, platform_args: tuple[str, ...], delete_all: bool,
           yes: bool, dry_run: bool, batch: bool, json_output: bool):
    """Delete content from platform(s).

    Removes the published content from specified platforms via their APIs.
    Updates the registry to mark the publication as deleted.

    Examples:
        crier delete article.md --from devto
        crier delete article.md --from devto --from bluesky
        crier delete article.md --all
        crier delete article.md --all --dry-run
    """
    import json as json_module

    from .registry import record_deletion

    # Batch mode implies --yes and JSON output
    if batch:
        yes = True
        json_output = True

    article = parse_markdown_file(file)

    tracked = find_tracked_article(article, file)

    if not article.canonical_url and tracked is None:
        if json_output:
            print(json_module.dumps({
                "success": False,
                "error": "Missing canonical_url in front matter",
            }))
        else:
            console.print("[red]Error: Missing canonical_url in front matter[/red]")
        raise SystemExit(1)

    # Get article data from registry
    article_data = _find_record(file)
    if not article_data:
        if json_output:
            print(json_module.dumps({"success": False, "error": "Not found in registry"}))
        else:
            console.print("[yellow]This file is not tracked in the registry.[/yellow]")
        raise SystemExit(1)

    canonical_url, registry_entry = article_data
    platforms_data = registry_entry.get("platforms", {})

    # Determine which platforms to delete from
    platforms_to_delete: list[str] = []

    if delete_all:
        # Delete from all platforms where not already deleted
        for platform_name, pub_data in platforms_data.items():
            if "deleted_at" not in pub_data:
                platforms_to_delete.append(platform_name)
    elif platform_args:
        platforms_to_delete = list(platform_args)
    else:
        if json_output:
            print(json_module.dumps({
                "success": False,
                "error": "Specify platforms with --from or use --all",
            }))
        else:
            console.print("[red]Error: Specify platforms with --from or use --all[/red]")
            console.print()
            console.print("Examples:")
            console.print("  crier delete article.md --from devto")
            console.print("  crier delete article.md --all")
        raise SystemExit(1)

    if not platforms_to_delete:
        if json_output:
            print(json_module.dumps({"success": True, "message": "No platforms to delete from"}))
        else:
            console.print("[yellow]No platforms to delete from (all already deleted?).[/yellow]")
        return

    # Dry run: preview deletions
    if dry_run:
        if not json_output:
            console.print("[bold]Dry Run Preview[/bold]")
            console.print("[dim]No changes will be made[/dim]\n")

            table = Table(title=f"Delete: {_plain(article.title)}")
            table.add_column("Platform", style="cyan")
            table.add_column("Status")
            table.add_column("Article ID")

            for platform_name in platforms_to_delete:
                pub_data = platforms_data.get(platform_name, {})
                article_id = pub_data.get("id", "unknown")

                if platform_name not in platforms_data:
                    table.add_row(_plain(platform_name), "[yellow]Not published[/yellow]", "-")
                elif "deleted_at" in pub_data:
                    table.add_row(platform_name, "[dim]Already deleted[/dim]", _plain(article_id))
                else:
                    platform_cls = PLATFORMS.get(platform_name)
                    if platform_cls and not platform_cls.supports_delete:
                        table.add_row(
                            platform_name,
                            "[yellow]API delete not supported[/yellow]",
                            _plain(article_id),
                        )
                    else:
                        table.add_row(
                            platform_name, "[green]Would delete[/green]", _plain(article_id)
                        )

            console.print(table)
        else:
            preview = {
                "command": "delete",
                "dry_run": True,
                "file": file,
                "platforms": platforms_to_delete,
            }
            print(json_module.dumps(preview, indent=2))
        return

    # Confirmation prompt
    if not yes and not json_output:
        console.print(f"[bold]Delete from {len(platforms_to_delete)} platform(s):[/bold]")
        for p in platforms_to_delete:
            console.print(f"  • {_plain(p)}")
        console.print()

        import questionary
        confirm = questionary.confirm("Proceed with deletion?", default=False).ask()
        if not confirm:
            console.print("[dim]Cancelled.[/dim]")
            return

    # Execute deletions
    results = []
    success_count = 0
    fail_count = 0

    for platform_name in platforms_to_delete:
        pub_data = platforms_data.get(platform_name, {})
        article_id = pub_data.get("id")

        # Check if already deleted
        if "deleted_at" in pub_data:
            results.append({
                "platform": platform_name,
                "success": True,
                "skipped": True,
                "reason": "Already deleted",
            })
            continue

        # Check if not published
        if platform_name not in platforms_data:
            results.append({
                "platform": platform_name,
                "success": False,
                "error": "Not published to this platform",
            })
            fail_count += 1
            continue

        # Check if platform exists
        if platform_name not in PLATFORMS:
            results.append({
                "platform": platform_name,
                "success": False,
                "error": "Unknown platform",
            })
            fail_count += 1
            continue

        platform_cls = PLATFORMS[platform_name]

        # Nothing was posted, or the platform returned no id for the post
        if not article_id:
            results.append({
                "platform": platform_name,
                "success": False,
                "error": f"No post id recorded. Delete manually at: {pub_data.get('url') or ''}",
            })
            fail_count += 1
            continue

        # Check if platform supports delete
        if not platform_cls.supports_delete:
            url = pub_data.get("url", "")
            results.append({
                "platform": platform_name,
                "success": False,
                "error": f"Platform does not support API deletion. Delete manually at: {url}",
            })
            fail_count += 1
            continue

        # Get API key
        api_key = get_api_key(platform_name)
        if not api_key or is_manual_mode_key(api_key) or is_import_mode_key(api_key):
            url = pub_data.get("url", "")
            results.append({
                "platform": platform_name,
                "success": False,
                "error": f"No API key configured. Delete manually at: {url}",
            })
            fail_count += 1
            continue

        # Execute deletion
        try:
            platform = platform_cls(api_key)
            delete_result = platform.delete(article_id)

            if delete_result.success:
                # Record deletion in registry
                record_deletion(canonical_url, platform_name)
                results.append({
                    "platform": platform_name,
                    "success": True,
                    "article_id": article_id,
                })
                success_count += 1
                if not json_output:
                    console.print(f"[green]✓[/green] Deleted from {platform_name}")
            else:
                results.append({
                    "platform": platform_name,
                    "success": False,
                    "error": delete_result.error,
                })
                fail_count += 1
                if not json_output:
                    console.print(f"[red]✗[/red] {platform_name}: {_plain(delete_result.error)}")

        except Exception as e:
            results.append({
                "platform": platform_name,
                "success": False,
                "error": str(e),
            })
            fail_count += 1
            if not json_output:
                console.print(f"[red]✗[/red] {platform_name}: {_plain(e)}")

    # Output JSON results
    if json_output:
        output = {
            "command": "delete",
            "file": file,
            "results": results,
            "summary": {
                "succeeded": success_count,
                "failed": fail_count,
            },
        }
        print(json_module.dumps(output, indent=2))

    # Exit code
    if fail_count > 0:
        if success_count > 0:
            raise SystemExit(2)  # Partial failure
        raise SystemExit(1)  # Complete failure


@cli.command()
@click.argument("file", type=click.Path(exists=True))
@click.option("--json", "json_output", is_flag=True,
              help="Output result as JSON")
def archive(file: str, json_output: bool):
    """Archive content (exclude from audit --publish).

    Archived content is marked as "retired" in the registry. It will be
    excluded from `crier audit --publish` by default, but remains visible
    in `crier status`.

    Use this when content is outdated but you don't want to delete it
    from platforms.

    Example:
        crier archive article.md
    """
    import json as json_module

    from .registry import is_archived, set_archived

    article = parse_markdown_file(file)

    tracked = find_tracked_article(article, file)

    if not article.canonical_url and tracked is None:
        if json_output:
            print(json_module.dumps({
                "success": False,
                "error": "Missing canonical_url in front matter",
            }))
        else:
            console.print("[red]Error: Missing canonical_url in front matter[/red]")
        raise SystemExit(1)

    # Check if already archived
    if tracked is not None and is_archived(tracked):
        if json_output:
            print(json_module.dumps({"success": True, "already_archived": True}))
        else:
            console.print("[yellow]Already archived.[/yellow]")
        return

    # Set archived
    if tracked is not None and set_archived(tracked, archived=True):
        if json_output:
            print(json_module.dumps({"success": True, "archived": True}))
        else:
            console.print(f"[green]✓ Archived: {article.title}[/green]")
            console.print("[dim]This content will be excluded from audit --publish.[/dim]")
    else:
        if json_output:
            print(json_module.dumps({"success": False, "error": "Not found in registry"}))
        else:
            console.print("[yellow]Not found in registry. Publish it first.[/yellow]")
        raise SystemExit(1)


@cli.command()
@click.argument("file", type=click.Path(exists=True))
@click.option("--json", "json_output", is_flag=True,
              help="Output result as JSON")
def unarchive(file: str, json_output: bool):
    """Unarchive content (include in audit --publish again).

    Reverses the effect of `crier archive`. The content will be included
    in `crier audit --publish` again.

    Example:
        crier unarchive article.md
    """
    import json as json_module

    from .registry import is_archived, set_archived

    article = parse_markdown_file(file)

    tracked = find_tracked_article(article, file)

    if not article.canonical_url and tracked is None:
        if json_output:
            print(json_module.dumps({
                "success": False,
                "error": "Missing canonical_url in front matter",
            }))
        else:
            console.print("[red]Error: Missing canonical_url in front matter[/red]")
        raise SystemExit(1)

    # Check if archived
    if tracked is None or not is_archived(tracked):
        if json_output:
            print(json_module.dumps({"success": True, "already_unarchived": True}))
        else:
            console.print("[yellow]Not archived.[/yellow]")
        return

    # Unarchive
    if set_archived(tracked, archived=False):
        if json_output:
            print(json_module.dumps({"success": True, "archived": False}))
        else:
            console.print(f"[green]✓ Unarchived: {article.title}[/green]")
            console.print("[dim]This content will be included in audit --publish again.[/dim]")
    else:
        if json_output:
            print(json_module.dumps({"success": False, "error": "Failed to unarchive"}))
        else:
            console.print("[red]Failed to unarchive.[/red]")
        raise SystemExit(1)


@cli.command()
@click.argument("file", type=click.Path(exists=True), required=False)
@click.option("--platform", "-p", "platforms", multiple=True,
              help="Filter to specific platforms")
@click.option("--refresh", is_flag=True,
              help="Refresh stats from platforms (ignore cache)")
@click.option("--json", "json_output", is_flag=True,
              help="Output result as JSON")
@click.option("--top", type=int, default=0,
              help="Show top N articles by engagement")
@click.option("--since", "since_str",
              help="Filter to articles published since (1d, 1w, 1m, or YYYY-MM-DD)")
@click.option("--compare", is_flag=True,
              help="Compare engagement across platforms for same content")
@click.option("--export", "export_format", type=click.Choice(["csv"]), default=None,
              help="Export stats in specified format")
def stats(file: str | None, platforms: tuple[str, ...], refresh: bool,
          json_output: bool, top: int, since_str: str | None,
          compare: bool, export_format: str | None):
    """Show engagement stats for published content.

    Without a file argument, shows aggregate stats across all content.
    With a file argument, shows detailed stats for that article.

    Examples:
        crier stats article.md
        crier stats article.md --refresh
        crier stats --top 10
        crier stats --since 1m
        crier stats --platform devto --json
    """
    import json as json_module

    from .platforms import get_platform
    from .registry import (
        get_all_articles,
        get_cached_stats,
        get_stats_age_seconds,
        save_stats,
    )

    # Parse --since filter
    since_date = None
    if since_str:
        since_date = _parse_date_filter(since_str)

    # Cache TTL: 1 hour
    CACHE_TTL_SECONDS = 3600

    def fetch_stats_for_platform(
        canonical_url: str, platform_name: str, article_id: str,
    ) -> dict | None:
        """Fetch stats from platform API and cache them."""
        try:
            api_key = get_api_key(platform_name)
            if not api_key or is_manual_mode_key(api_key) or is_import_mode_key(api_key):
                return None

            platform_cls = get_platform(platform_name)
            platform_obj = platform_cls(api_key)
            if not platform_obj.supports_stats:
                return None

            stats_result = platform_obj.get_stats(article_id)
            if stats_result:
                # Cache the stats
                save_stats(
                    canonical_url,
                    platform_name,
                    views=stats_result.views,
                    likes=stats_result.likes,
                    comments=stats_result.comments,
                    reposts=stats_result.reposts,
                )
                return {
                    "views": stats_result.views,
                    "likes": stats_result.likes,
                    "comments": stats_result.comments,
                    "reposts": stats_result.reposts,
                }
        except Exception:
            pass
        return None

    def get_or_fetch_stats(canonical_url: str, platform_name: str, article_id: str) -> dict | None:
        """Get cached stats or fetch fresh ones."""
        if not refresh:
            # Check cache age
            age = get_stats_age_seconds(canonical_url, platform_name)
            if age is not None and age < CACHE_TTL_SECONDS:
                cached = get_cached_stats(canonical_url, platform_name)
                if cached:
                    return {
                        "views": cached.get("views"),
                        "likes": cached.get("likes"),
                        "comments": cached.get("comments"),
                        "reposts": cached.get("reposts"),
                        "fetched_at": cached.get("fetched_at"),
                    }

        # Fetch fresh stats
        return fetch_stats_for_platform(canonical_url, platform_name, article_id)

    def format_number(n: int | None) -> str:
        """Format number with commas, or - if None."""
        if n is None:
            return "-"
        return f"{n:,}"

    def format_time_ago(iso_str: str | None) -> str:
        """Format ISO timestamp as 'X ago'."""
        if not iso_str:
            return "-"
        try:
            dt = datetime.fromisoformat(iso_str)
            now = datetime.now(dt.tzinfo)
            delta = now - dt
            if delta.total_seconds() < 60:
                return "just now"
            elif delta.total_seconds() < 3600:
                mins = int(delta.total_seconds() / 60)
                return f"{mins}m ago"
            elif delta.total_seconds() < 86400:
                hours = int(delta.total_seconds() / 3600)
                return f"{hours}h ago"
            else:
                days = int(delta.total_seconds() / 86400)
                return f"{days}d ago"
        except Exception:
            return "-"

    # Single article mode
    if file:
        article = parse_markdown_file(file)
        result = _find_record(file)
        if not article.canonical_url and not result:
            if json_output:
                print(json_module.dumps({
                "success": False,
                "error": "Missing canonical_url in front matter",
            }))
            else:
                console.print("[red]Error: Missing canonical_url in front matter[/red]")
            raise SystemExit(1)

        if not result:
            if json_output:
                print(json_module.dumps({"success": False, "error": "Not found in registry"}))
            else:
                console.print("[yellow]Not found in registry. Publish it first.[/yellow]")
            raise SystemExit(1)

        canonical_url, article_data = result
        article_platforms = article_data.get("platforms", {})

        # Filter platforms if specified
        if platforms:
            article_platforms = {k: v for k, v in article_platforms.items() if k in platforms}

        if not article_platforms:
            if json_output:
                print(json_module.dumps({"success": False, "error": "No matching platforms found"}))
            else:
                console.print("[yellow]No matching platforms found.[/yellow]")
            raise SystemExit(1)

        # Gather stats for each platform
        stats_data = []
        totals = {"views": 0, "likes": 0, "comments": 0, "reposts": 0}
        platforms_without_stats = []

        for platform_name, pub_data in article_platforms.items():
            if pub_data.get("deleted_at"):
                continue

            article_id = pub_data.get("id")
            if not article_id:
                continue

            stats_result = get_or_fetch_stats(canonical_url, platform_name, article_id)
            if stats_result:
                stats_data.append({
                    "platform": platform_name,
                    "url": pub_data.get("url"),
                    **stats_result,
                })
                for key in totals:
                    if stats_result.get(key) is not None:
                        totals[key] += stats_result[key]
            else:
                # Check if platform supports stats
                try:
                    api_key = get_api_key(platform_name)
                    has_real_key = (
                        api_key
                        and not is_manual_mode_key(api_key)
                        and not is_import_mode_key(api_key)
                    )
                    if has_real_key:
                        platform_cls = get_platform(platform_name)
                        platform_obj = platform_cls(api_key)
                        if not platform_obj.supports_stats:
                            platforms_without_stats.append(platform_name)
                except Exception:
                    pass

        # --compare: show comparison table across platforms
        if compare and stats_data:
            if json_output:
                output = {
                    "success": True,
                    "title": article.title,
                    "canonical_url": canonical_url,
                    "compare": stats_data,
                }
                print(json_module.dumps(output, indent=2))
            elif export_format == "csv":
                import csv
                import io
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerow(["canonical_url", "title", "platform", "views", "likes", "comments", "reposts"])
                for s in stats_data:
                    writer.writerow([
                        canonical_url,
                        article.title,
                        s["platform"],
                        s.get("views") if s.get("views") is not None else "",
                        s.get("likes") if s.get("likes") is not None else "",
                        s.get("comments") if s.get("comments") is not None else "",
                        s.get("reposts") if s.get("reposts") is not None else "",
                    ])
                print(buf.getvalue(), end="")
            else:
                console.print(f"\n[bold]Comparison: {article.title}[/bold]\n")
                table = Table(show_header=True, header_style="bold")
                table.add_column("Platform")
                table.add_column("Views", justify="right")
                table.add_column("Likes", justify="right")
                table.add_column("Comments", justify="right")
                table.add_column("Reposts", justify="right")

                for s in stats_data:
                    table.add_row(
                        s["platform"],
                        format_number(s.get("views")),
                        format_number(s.get("likes")),
                        format_number(s.get("comments")),
                        format_number(s.get("reposts")),
                    )

                console.print(table)
            return

        # --export csv for single-file mode
        if export_format == "csv":
            import csv
            import io
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["canonical_url", "title", "platform", "views", "likes", "comments", "reposts"])
            for s in stats_data:
                writer.writerow([
                    canonical_url,
                    article.title,
                    s["platform"],
                    s.get("views") if s.get("views") is not None else "",
                    s.get("likes") if s.get("likes") is not None else "",
                    s.get("comments") if s.get("comments") is not None else "",
                    s.get("reposts") if s.get("reposts") is not None else "",
                ])
            print(buf.getvalue(), end="")
            return

        if json_output:
            output = {
                "success": True,
                "title": article.title,
                "canonical_url": canonical_url,
                "platforms": stats_data,
                "totals": totals,
            }
            if platforms_without_stats:
                output["platforms_without_stats"] = platforms_without_stats
            print(json_module.dumps(output, indent=2))
        else:
            console.print(f"\n[bold]{article.title}[/bold]")
            console.print("=" * len(article.title))
            console.print()

            if stats_data:
                table = Table(show_header=True, header_style="bold")
                table.add_column("Platform")
                table.add_column("Views", justify="right")
                table.add_column("Likes", justify="right")
                table.add_column("Comments", justify="right")
                table.add_column("Reposts", justify="right")
                table.add_column("Last Updated")

                for s in stats_data:
                    table.add_row(
                        s["platform"],
                        format_number(s.get("views")),
                        format_number(s.get("likes")),
                        format_number(s.get("comments")),
                        format_number(s.get("reposts")),
                        format_time_ago(s.get("fetched_at")),
                    )

                # Add totals row
                table.add_row(
                    "[bold]Total[/bold]",
                    format_number(totals["views"] or None),
                    format_number(totals["likes"] or None),
                    format_number(totals["comments"] or None),
                    format_number(totals["reposts"] or None),
                    "",
                    style="bold",
                )

                console.print(table)

            if platforms_without_stats:
                no_stats = ', '.join(platforms_without_stats)
                console.print(
                    f"\n[dim]Note: {no_stats}"
                    f" do not provide stats via API[/dim]"
                )

        return

    # Aggregate mode (no file specified)
    all_articles = get_all_articles()
    if not all_articles:
        if json_output:
            print(json_module.dumps({"success": False, "error": "No articles in registry"}))
        else:
            console.print("[yellow]No articles in registry. Publish some content first.[/yellow]")
        raise SystemExit(1)

    # Collect stats for all articles
    article_stats = []
    grand_totals = {"views": 0, "likes": 0, "comments": 0, "reposts": 0}
    platforms_seen = set()

    for canonical_url, article_data in all_articles.items():
        # Apply --since filter
        if since_date:
            # Check if any publication is after since_date
            any_after = False
            for pub_data in article_data.get("platforms", {}).values():
                pub_date_str = pub_data.get("published_at")
                if pub_date_str:
                    try:
                        pub_date = datetime.fromisoformat(pub_date_str)
                        if pub_date.date() >= since_date:
                            any_after = True
                            break
                    except Exception:
                        pass
            if not any_after:
                continue

        article_totals = {"views": 0, "likes": 0, "comments": 0, "reposts": 0}
        article_platforms = []

        for platform_name, pub_data in article_data.get("platforms", {}).items():
            if pub_data.get("deleted_at"):
                continue

            # Filter platforms if specified
            if platforms and platform_name not in platforms:
                continue

            article_id = pub_data.get("id")
            if not article_id:
                continue

            stats_result = get_or_fetch_stats(canonical_url, platform_name, article_id)
            if stats_result:
                platforms_seen.add(platform_name)
                article_platforms.append(platform_name)
                for key in article_totals:
                    if stats_result.get(key) is not None:
                        article_totals[key] += stats_result[key]
                        grand_totals[key] += stats_result[key]

        if article_platforms:
            engagement_score = (
                (article_totals["likes"] or 0) +
                (article_totals["comments"] or 0) * 2 +
                (article_totals["reposts"] or 0) * 3
            )
            article_stats.append({
                "canonical_url": canonical_url,
                "title": article_data.get("title", "Untitled"),
                "platforms": article_platforms,
                **article_totals,
                "engagement_score": engagement_score,
            })

    # Sort by engagement score
    article_stats.sort(key=lambda x: x["engagement_score"], reverse=True)

    # Apply --top filter
    if top > 0:
        article_stats = article_stats[:top]

    # --export csv for aggregate mode
    if export_format == "csv":
        import csv
        import io
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["canonical_url", "title", "platform", "views", "likes", "comments", "reposts"])
        for a in article_stats:
            for p in a["platforms"]:
                writer.writerow([
                    a["canonical_url"],
                    a["title"],
                    p,
                    a.get("views") if a.get("views") is not None else "",
                    a.get("likes") if a.get("likes") is not None else "",
                    a.get("comments") if a.get("comments") is not None else "",
                    a.get("reposts") if a.get("reposts") is not None else "",
                ])
        print(buf.getvalue(), end="")
        return

    if json_output:
        output = {
            "success": True,
            "articles": article_stats,
            "totals": grand_totals,
            "platforms": list(platforms_seen),
        }
        print(json_module.dumps(output, indent=2))
    else:
        title = "Content Stats"
        if top > 0:
            title = f"Top {top} Articles by Engagement"
        if since_str:
            title += f" (since {since_str})"

        console.print(f"\n[bold]{title}[/bold]")
        console.print("=" * len(title))
        console.print()

        if article_stats:
            table = Table(show_header=True, header_style="bold")
            table.add_column("#", justify="right")
            table.add_column("Title", max_width=40)
            table.add_column("Views", justify="right")
            table.add_column("Likes", justify="right")
            table.add_column("Comments", justify="right")
            table.add_column("Platforms")

            for i, a in enumerate(article_stats, 1):
                title_str = a["title"][:37] + "..." if len(a["title"]) > 40 else a["title"]
                table.add_row(
                    str(i),
                    title_str,
                    format_number(a.get("views")),
                    format_number(a.get("likes")),
                    format_number(a.get("comments")),
                    ", ".join(a["platforms"]),
                )

            console.print(table)

            console.print("\n[bold]Summary[/bold]")
            console.print(f"  Total views: {format_number(grand_totals['views'] or None)}")
            console.print(f"  Total likes: {format_number(grand_totals['likes'] or None)}")
            console.print(f"  Total comments: {format_number(grand_totals['comments'] or None)}")
            console.print(f"  Total reposts: {format_number(grand_totals['reposts'] or None)}")
            console.print(f"  Platforms: {', '.join(sorted(platforms_seen))}")
        else:
            console.print("[yellow]No stats available for the specified criteria.[/yellow]")


@cli.command()
@click.option("--json", "json_output", is_flag=True, help="Output as JSON.")
def summary(json_output):
    """Show registry summary statistics. No API calls.

    Displays article counts by section and platform, and identifies
    articles with no platform publications.
    """
    import json as json_mod

    from .registry import load_registry

    registry = load_registry()
    articles = registry.get("articles", {})

    total = len(articles)
    by_section: dict[str, int] = {}
    by_platform: dict[str, int] = {}
    unposted = []

    for canonical_url, article in articles.items():
        # Count by section
        section = article.get("section", "unknown")
        by_section[section] = by_section.get(section, 0) + 1

        # Count by platform
        platforms = article.get("platforms", {})
        if not platforms:
            unposted.append(canonical_url)
        for platform_name in platforms:
            by_platform[platform_name] = by_platform.get(platform_name, 0) + 1

    if json_output:
        data = {
            "total_articles": total,
            "by_section": by_section,
            "by_platform": by_platform,
            "unposted_count": len(unposted),
            "unposted": unposted,
        }
        console.print(json_mod.dumps(data, indent=2))
        return

    # Rich table output
    console.print("\n[bold]Registry Summary[/bold]\n")
    console.print(f"Total articles: [bold]{total}[/bold]")
    console.print(f"Unposted: [bold]{len(unposted)}[/bold]\n")

    if by_section:
        section_table = Table(title="Articles by Section")
        section_table.add_column("Section", style="cyan")
        section_table.add_column("Count", justify="right")
        for section, count in sorted(by_section.items(), key=lambda x: -x[1]):
            section_table.add_row(section, str(count))
        console.print(section_table)
        console.print()

    if by_platform:
        platform_table = Table(title="Publications by Platform")
        platform_table.add_column("Platform", style="green")
        platform_table.add_column("Count", justify="right")
        for platform, count in sorted(by_platform.items(), key=lambda x: -x[1]):
            platform_table.add_row(platform, str(count))
        console.print(platform_table)


@cli.command()
@click.option("--http", is_flag=True, help="Run as HTTP/SSE server instead of stdio")
def mcp(http):
    """Start the crier MCP server for Claude Code integration.

    \b
    By default, runs as a stdio server (for Claude Code).
    Use --http for HTTP/SSE mode (for testing).

    \b
    Tools exposed:
      crier_query         Search articles by section, platform, archived
      crier_missing       Find content not published to platforms
      crier_article       Get full article details
      crier_publications  List publications for a platform
      crier_record        Record a manual publication
      crier_stats         Get cached engagement stats
      crier_sql           Execute SELECT queries on the registry
      crier_summary       Get registry summary statistics
    """
    from .mcp_server import mcp as mcp_server

    if http:
        mcp_server.run(transport="sse")
    else:
        mcp_server.run(transport="stdio")


@cli.command()
@click.argument("path", required=False, default=None)
@click.option("--output", "-o", "output_file", default=None,
              help="Write feed to file (default: stdout)")
@click.option("--format", "-f", "feed_format", type=click.Choice(["rss", "atom"]),
              default="rss", help="Feed format (default: rss)")
@click.option("--limit", "-n", type=int, default=20,
              help="Maximum number of items (default: 20)")
@click.option("--tag", "-T", "tag_filter", multiple=True,
              help="Only include content with these tags")
@click.option("--since", "since_date", default=None,
              help="Only include content from this date (e.g., 1w, 7d, 2025-01-01)")
@click.option("--until", "until_date", default=None,
              help="Only include content until this date")
@click.option("--title", default=None,
              help="Feed title (default: 'Content Feed')")
@click.option("--description", default=None,
              help="Feed description")
def feed(path: str | None, output_file: str | None, feed_format: str,
         limit: int, tag_filter: tuple[str, ...], since_date: str | None,
         until_date: str | None, title: str | None, description: str | None):
    """Generate RSS or Atom feed from content files.

    PATH can be a directory to scan. If not provided, uses configured content_paths.

    \b
    Examples:
      crier feed                           # RSS to stdout
      crier feed --output feed.xml         # Write to file
      crier feed --format atom             # Atom format
      crier feed --limit 10 --tag python   # Filter by tag, limit 10
    """
    from .feed import generate_feed

    # Find content files
    files = _find_content_files(path)

    if not files:
        console.print("[yellow]No content files found.[/yellow]", err=True)
        raise SystemExit(1)

    # Parse date filters
    since = _parse_date_filter(since_date) if since_date else None
    until = _parse_date_filter(until_date) if until_date else None
    if since:
        from datetime import timezone as tz
        since = since.replace(tzinfo=tz.utc)
    if until:
        from datetime import timezone as tz
        until = until.replace(tzinfo=tz.utc)

    # Parse tag filter
    tags = {t.lower().strip() for t in tag_filter} if tag_filter else None

    try:
        xml = generate_feed(
            files=files,
            format=feed_format,
            title=title,
            description=description,
            limit=limit,
            tag_filter=tags,
            since=since,
            until=until,
        )
    except ValueError as e:
        console.print(f"[red]Error: {e}[/red]", err=True)
        raise SystemExit(1)

    if output_file:
        Path(output_file).write_text(xml)
        console.print(f"[green]Feed written to {output_file}[/green]", err=True)
    else:
        click.echo(xml)


if __name__ == "__main__":
    cli()
