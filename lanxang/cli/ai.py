"""The AI model: status, analysis and chat."""

import json
from dataclasses import asdict

import typer
from lanxang.actions import ACTIONS, PLAN_STEP_EVENT_TYPES, execute_action
from lanxang.config import load_config
from lanxang.events import LanxangEvent
from lanxang.knowledge.queries import KnowledgeQueries
from lanxang.knowledge.store import KnowledgeStore
from lanxang.core.application import application
from lanxang.intelligence.agent import LanxangAgent
from lanxang.intelligence.analyzer import LanxangAnalyzer
from lanxang.intelligence.checkup import check_up
from lanxang.intelligence.providers import AIProviderError, get_provider
from lanxang.intelligence.tools import build_tools

from lanxang.cli.app import app, console


def _open_alerts():

    from lanxang.alerts import AlertStore
    from lanxang.clock import utcnow

    try:
        return AlertStore().listing(utcnow())["open"]
    except Exception:                       # the check-up still has the rest to go on
        return []


@app.command()
def intelligence():
    """
    Display Lanxang intelligence context.
    """

    query = KnowledgeQueries()

    environment = query.latest_environment()

    console.print(
        "[bold blue]Lanxang Intelligence[/bold blue]\n"
    )

    if not environment:

        console.print(
            "[yellow]No environment data found.[/yellow]"
        )

        console.print(
            "Run: lanxang discover"
        )

        return

    console.print(
        environment
    )


@app.command()
def analyze(
    json_output: bool = typer.Option(
        False, "--json",
        help="Print machine-readable JSON instead of formatted output."
    )
):
    """
    Analyze the latest environment snapshot with AI and
    produce a summary and recommendations.
    """

    if not json_output:

        console.print(
            "[bold blue]Lanxang Analysis[/bold blue]\n"
        )

    query = KnowledgeQueries()

    environment = query.latest_environment()

    if not environment:

        if json_output:

            print(json.dumps(None))

        else:

            console.print(
                "[yellow]No environment data found.[/yellow]"
            )

            console.print(
                "Run: lanxang discover"
            )

        return

    settings = load_config()

    from lanxang.alerts.outbox import batching
    from lanxang.intelligence import health

    if batching() and health.wait("checkup"):      # the scan loop asks on every pass until it worked once that day

        raise typer.Exit(code=1)

    try:

        provider = get_provider(settings.intelligence)

        if settings.intelligence.provider == "ollama":      # a small local model can't take the whole snapshot

            result = check_up(provider, environment, _open_alerts())

        else:

            result = LanxangAnalyzer(provider).analyze(environment, build_tools(settings))

        health.record(job="checkup")

    except AIProviderError as error:

        if settings.intelligence.provider != "none":

            health.record(str(error), job="checkup")

        if json_output:

            print(json.dumps({"error": str(error)}, indent=2))

        else:

            console.print(
                f"[red]Analysis failed:[/red] {error}"
            )

        raise typer.Exit(code=1)

    if json_output:

        print(
            json.dumps(
                {
                    **asdict(result),
                    "provider": settings.intelligence.provider,
                    "model": settings.intelligence.model
                },
                indent=2
            )
        )

    else:

        console.print(
            f"{result.summary}\n"
        )

        severity_styles = {
            "critical": "bold red",
            "warning": "yellow",
            "info": "cyan"
        }

        if not result.recommendations:

            console.print(
                "[green]No recommendations at this time.[/green]"
            )

        for recommendation in result.recommendations:

            style = severity_styles.get(
                recommendation.severity, "white"
            )

            console.print(
                f"[{style}]● {recommendation.title}[/{style}] "
                f"({recommendation.severity})"
            )

            console.print(
                f"  {recommendation.detail}"
            )

            if recommendation.action:

                definition = ACTIONS.get(
                    recommendation.action.type
                )

                if definition:

                    console.print(
                        f"\n  [cyan]→ Suggested:[/cyan] "
                        f"{definition.command_template(recommendation.action)}"
                    )

            console.print()

        if result.plan:

            console.print(
                f"[bold]Suggested plan:[/bold] {result.plan.summary}\n"
            )

            for index, step in enumerate(result.plan.steps, start=1):

                definition = ACTIONS.get(step.action.type)

                if not definition:
                    continue

                console.print(
                    f"  {index}. {definition.command_template(step.action)}"
                )

                console.print(
                    f"     ({step.rationale})\n"
                )

            console.print(
                "Each step runs one at a time, with its own confirmation.\n"
            )

        if result.plan and typer.confirm("Run this plan now?"):

            for index, step in enumerate(result.plan.steps, start=1):

                definition = ACTIONS.get(step.action.type)

                console.print(
                    f"\nStep {index}: {definition.command_template(step.action)}"
                )

                console.print(
                    f"  ({step.rationale})"
                )

                if not typer.confirm("Run this step?"):

                    console.print(
                        "[yellow]Stopped - remaining steps not run.[/yellow]"
                    )

                    break

                step_result = execute_action(step.action)

                application.runtime.events.publish(
                    LanxangEvent(
                        event_type=PLAN_STEP_EVENT_TYPES[step.action.type],
                        source="PlanStep",
                        payload={
                            "target": step.action.target,
                            "result": step_result
                        }
                    )
                )

                if not step_result["success"]:

                    console.print(
                        f"[red]Step failed: {step_result['error']}[/red]"
                    )

                    console.print(
                        "[yellow]Stopped - remaining steps not run.[/yellow]"
                    )

                    break

                console.print(
                    f"[green]✓ Step {index} complete[/green]"
                )

            else:

                console.print(
                    "\n[green]✓ Plan complete[/green]"
                )

    store = KnowledgeStore()

    store.save_analysis(
        result,
        provider=settings.intelligence.provider,
        model=settings.intelligence.model
    )

    runtime = application.runtime

    runtime.events.publish(
        LanxangEvent(
            event_type="lanxang.analysis.completed",
            source="LanxangAnalyzer",
            payload={
                "provider": settings.intelligence.provider,
                "model": settings.intelligence.model,
                "recommendation_count": len(result.recommendations)
            }
        )
    )


@app.command()
def chat():
    """
    Interactive chat with Lanxang about your infrastructure. Lanxang can
    look up live container/Proxmox/monitoring state and recent
    history as needed - unlike lanxang analyze, no prior lanxang discover
    is required. Type 'exit' or 'quit' to end the session.
    """

    console.print(
        "[bold blue]Lanxang Chat[/bold blue]\n"
    )

    settings = load_config()

    try:
        provider = get_provider(settings.intelligence)

    except AIProviderError as error:

        console.print(
            f"[red]{error}[/red]"
        )

        return

    agent = LanxangAgent(provider, settings)

    console.print(
        "Ask about your infrastructure. Type 'exit' to quit.\n"
    )

    messages = []
    transcript = []

    while True:

        try:
            user_input = typer.prompt("You")

        except (EOFError, KeyboardInterrupt):

            console.print()

            break

        if user_input.strip().lower() in {"exit", "quit"}:
            break

        messages.append({
            "role": "user",
            "content": user_input
        })

        transcript.append({
            "role": "user",
            "content": user_input
        })

        try:
            reply = agent.converse(list(messages))

        except AIProviderError as error:

            messages.pop()  # drop the question - this turn never got a reply

            console.print(
                f"\n[red]{error}[/red]\n"
            )

            continue

        messages.append({
            "role": "assistant",
            "content": reply.text
        })

        transcript.append({
            "role": "assistant",
            "content": reply.text
        })

        console.print(
            f"\n[bold]Lanxang:[/bold] {reply.text}\n"
        )

        if reply.action:

            definition = ACTIONS.get(reply.action.type)

            if definition:

                console.print(
                    f"[cyan]→ Suggested:[/cyan] "
                    f"{definition.command_template(reply.action)}\n"
                )

        if reply.plan:

            console.print(
                f"[bold]Suggested plan:[/bold] {reply.plan.summary}\n"
            )

            for index, step in enumerate(reply.plan.steps, start=1):

                definition = ACTIONS.get(step.action.type)

                if not definition:
                    continue

                console.print(
                    f"  {index}. {definition.command_template(step.action)}"
                )

                console.print(
                    f"     ({step.rationale})\n"
                )

            console.print(
                "Each step runs one at a time, with its own confirmation.\n"
            )

            if typer.confirm("Run this plan now?"):

                for index, step in enumerate(reply.plan.steps, start=1):

                    definition = ACTIONS.get(step.action.type)

                    console.print(
                        f"\nStep {index}: "
                        f"{definition.command_template(step.action)}"
                    )

                    console.print(
                        f"  ({step.rationale})"
                    )

                    if not typer.confirm("Run this step?"):

                        console.print(
                            "[yellow]Stopped - remaining steps not "
                            "run.[/yellow]"
                        )

                        break

                    step_result = execute_action(step.action)

                    application.runtime.events.publish(
                        LanxangEvent(
                            event_type=(
                                PLAN_STEP_EVENT_TYPES[step.action.type]
                            ),
                            source="PlanStep",
                            payload={
                                "target": step.action.target,
                                "result": step_result
                            }
                        )
                    )

                    if not step_result["success"]:

                        console.print(
                            f"[red]Step failed: "
                            f"{step_result['error']}[/red]"
                        )

                        console.print(
                            "[yellow]Stopped - remaining steps not "
                            "run.[/yellow]"
                        )

                        break

                    console.print(
                        f"[green]✓ Step {index} complete[/green]"
                    )

                else:

                    console.print(
                        "\n[green]✓ Plan complete[/green]"
                    )

    if transcript:

        runtime = application.runtime

        runtime.events.publish(
            LanxangEvent(
                event_type="lanxang.chat.transcript_saved",
                source="LanxangChat",
                payload={"messages": transcript}
            )
        )

    console.print(
        "[green]Chat ended.[/green]"
    )


analyst_app = typer.Typer(name="analyst", help="The security analyst (intelligence.analyst).")


def _rate(suite, status, model, pause, json_output, noun):
    """Run one test suite (evals or evals.chat) against a model, save the result for Setup and print it."""

    from rich.markup import escape

    from lanxang.clock import utcnow
    from lanxang.intelligence import evals
    from lanxang.posture.store import PostureStore

    settings = load_config()

    if model:
        settings.intelligence.model = model

    try:
        provider = get_provider(settings.intelligence)
    except AIProviderError as error:
        console.print(f"[red]{error}[/red]")
        raise typer.Exit(1)

    def progress(done, total, row):
        if not json_output:
            console.print(escape(f"{done}/{total} {row['id']}: {row['seconds']:.1f}s {row['problem'][:200] or 'ok'}"))

    result = suite.run(settings, provider=provider, pause=pause, progress=progress)

    if not evals.reached(result):
        problem = result["cases"][0]["problem"][:200] if result["cases"] else "no cases"
        console.print(f"[red]Could not get an answer from {escape(settings.intelligence.model)}: "
                      f"{escape(problem)}[/red]")
        raise typer.Exit(1)

    PostureStore().set_status(f"{status}:{settings.intelligence.model}", True, result, utcnow())

    if json_output:
        print(json.dumps(result))
        return

    for key, name in suite.CATEGORY_NAMES.items():
        console.print(f"{name}: {result['scores'][key]}")
    speed = result["median_seconds"]
    console.print(f"Speed: {speed}s per answered {noun} (median)" if speed is not None else "Speed: n/a")
    console.print(f"[bold]{escape(result['model'])}: {result['overall']}/100 - {escape(result['label'])}[/bold]")


@analyst_app.command("test")
def analyst_test(
    model: str = typer.Option("", "--model", help="Model to rate (default: intelligence.model)"),
    pause: float = typer.Option(10.0, "--pause", help="Seconds to rest between cases, so the GPU isn't hammered"),
    json_output: bool = typer.Option(False, "--json", help="Print the result as JSON")
):
    """
    Rate a model as a security analyst: run 20 made-up incidents through it and grade
    the answers - right call, sticks to facts, catches what matters, stays calm,
    reliable output - plus its speed. Changes nothing; the result is kept for Setup.
    """

    from lanxang.intelligence import evals

    _rate(evals, "analyst_test", model, pause, json_output, "brief")


@app.command("chat-test")
def chat_test(
    model: str = typer.Option("", "--model", help="Model to rate (default: intelligence.model)"),
    pause: float = typer.Option(10.0, "--pause", help="Seconds to rest between questions, so the GPU isn't hammered"),
    json_output: bool = typer.Option(False, "--json", help="Print the result as JSON")
):
    """
    Rate a model for chat: ask it 15 questions about a made-up homelab, with the real
    chat tools answering from made-up data, and grade the answers - looks things up,
    sticks to facts, answers the question, keeps it short, reliable output - plus its
    speed. Changes nothing; the result is kept for Setup.
    """

    from lanxang.intelligence.evals import chat

    _rate(chat, chat.STATUS, model, pause, json_output, "reply")


app.add_typer(analyst_app)
