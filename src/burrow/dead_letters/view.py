from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, SelectionList, Static, Switch

from burrow.broker.client import Broker, BrokerError, DemoBroker
from burrow.core.models import Delivery, terminal_text
from burrow.dead_letters.core import (
    DEFAULT_REPLAY_RATE,
    MAX_SAMPLE,
    QUEUE_TYPES,
    Death,
    ReplayResult,
    discover,
    group,
    inspect,
    move_problem,
    preview,
    replay,
    replay_items,
    sample,
    scope_for,
)
from burrow.publish.delivery_view import DeliveryReview
from burrow.routing.core import load_snapshot
from burrow.ui.widgets import Question

if TYPE_CHECKING:
    from burrow.app import BurrowApp


def group_label(death: Death) -> str:
    route = (
        f"{death.exchange or '(default)'} / {', '.join(key or '(empty key)' for key in death.keys)}"
        if death.exchange is not None and death.keys
        else "Unknown route"
    )
    return f"{death.reason or 'Unknown reason'} · {death.queue or 'Unknown queue'} · {route}"


class DeadLetterScreen(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(self, broker: Broker | DemoBroker, queue: str = "") -> None:
        super().__init__()
        self.broker = broker
        self.initial = queue
        self.topology: dict = {}
        self.deliveries: tuple[Delivery, ...] = ()
        self.rows: list[tuple[Death, dict]] = []
        self.sampled_queue = ""
        self.busy = False
        self.stop = asyncio.Event()

    @property
    def rabbit_app(self) -> BurrowApp:
        return cast("BurrowApp", self.app)

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog", id="dead-letter-dialog"):
            yield Label("Dead letters", classes="dialog-title")
            yield Label(terminal_text(self.broker.label), markup=False)
            with VerticalScroll():
                yield Select([], prompt="Choose a dead-letter queue", id="dead-letter-queue")
                yield Static("", id="dead-letter-detection", markup=False)
                with Horizontal(classes="switch-row"):
                    yield Label("Show all queues")
                    yield Switch(id="dead-letter-all")
                with Horizontal(id="dead-letter-sample-actions"):
                    yield Button("Mark queue", id="dead-letter-mark", disabled=True)
                    yield Button(
                        "Sample", id="dead-letter-sample", variant="primary", disabled=True
                    )
                    yield Input(
                        "20", type="integer", id="dead-letter-limit", tooltip="Sample size (1–100)"
                    )
                with Vertical(id="dead-letter-sample-pane"):
                    yield Label("Sampled messages", id="dead-letter-list-title")
                    yield SelectionList[int](id="dead-letter-list")
                    yield Static("", id="dead-letter-detail", markup=False)
                    yield Select(
                        [
                            ("Copy · retain originals", "copy"),
                            ("Move · acknowledge originals", "move"),
                        ],
                        value="copy",
                        allow_blank=False,
                        id="dead-letter-mode",
                    )
                    yield Select(
                        [("Original route", "original"), ("Choose a route", "chosen")],
                        value="original",
                        allow_blank=False,
                        id="dead-letter-destination",
                    )
                    with Vertical(id="dead-letter-route"):
                        yield Label("Exchange (blank for default)")
                        yield Input(id="dead-letter-exchange")
                        yield Label("Routing key")
                        yield Input(id="dead-letter-key")
                    yield Label("Maximum messages per second")
                    yield Input(str(DEFAULT_REPLAY_RATE), type="number", id="dead-letter-rate")
                    with VerticalScroll(id="dead-letter-result-scroll", can_focus=True):
                        yield Static("", id="dead-letter-results", markup=False)
            yield Label("", id="dead-letter-status", markup=False)
            with Horizontal(classes="tool-actions"):
                yield Button(
                    "Review replay", id="dead-letter-review", variant="primary", disabled=True
                )
                yield Button("Stop", id="dead-letter-stop", disabled=True)
                yield Button("Close", id="dead-letter-close")

    def on_mount(self) -> None:
        self.route_changed()
        self.queue_changed()
        self.query_one("#dead-letter-result-scroll").display = False
        self.refresh_queues()

    def status(self, value: str) -> None:
        self.query_one("#dead-letter-status", Label).update(terminal_text(value))

    def queue_name(self) -> str:
        value = self.query_one("#dead-letter-queue", Select).value
        return value if isinstance(value, str) else ""

    def marked(self) -> list[str]:
        return self.rabbit_app.settings.dead_letter_marks.get(scope_for(self.broker), [])

    @work(exclusive=True, group="dead-letter-load")
    async def refresh_queues(self) -> None:
        self.status("Discovering dead-letter queues…")
        try:
            self.topology = await load_snapshot(self.broker)
        except (BrokerError, ValueError) as exc:
            self.status(str(exc))
            return
        self.status("")
        found = discover(self.topology, self.marked())
        if not found:
            self.status("No dead-letter queues detected. Show all queues to mark one.")
        switch = self.query_one("#dead-letter-all", Switch)
        if self.initial and self.initial not in found:
            switch.value = True
        self.update_options(self.initial)

    def update_options(self, selected: str) -> None:
        names = discover(self.topology, self.marked())
        if self.query_one("#dead-letter-all", Switch).value:
            names = {
                row["name"]: names.get(row["name"], ())
                for row in self.topology.get("queues", [])
                if row.get("type") in QUEUE_TYPES
            }
        select = self.query_one("#dead-letter-queue", Select)
        select.set_options((terminal_text(name), name) for name in names)
        select.value = selected if selected in names else next(iter(names), Select.NULL)
        self.queue_changed()

    @on(Switch.Changed, "#dead-letter-all")
    def show_all(self) -> None:
        self.update_options(self.queue_name())

    @on(Select.Changed, "#dead-letter-queue")
    def queue_changed(self) -> None:
        name = self.queue_name()
        detected = discover(self.topology, self.marked()).get(name, ()) if self.topology else ()
        self.query_one("#dead-letter-detection", Static).update(
            terminal_text(", ".join(detected) if detected else "Available to mark" if name else "")
        )
        mark = self.query_one("#dead-letter-mark", Button)
        mark.label = "Unmark" if name in self.marked() else "Mark queue"
        mark.disabled = self.busy or not name
        self.query_one("#dead-letter-all", Switch).disabled = self.busy
        self.query_one("#dead-letter-queue", Select).disabled = self.busy
        self.query_one("#dead-letter-sample", Button).disabled = (
            self.busy or not name or self.broker.read_only
        )
        self.query_one("#dead-letter-sample-pane").display = (
            bool(self.rows) and self.sampled_queue == name
        )
        self.query_one("#dead-letter-review", Button).disabled = (
            self.busy or not self.deliveries or self.sampled_queue != name or self.broker.read_only
        )

    @on(Button.Pressed, "#dead-letter-mark")
    @work(exclusive=True, group="dead-letter-mark")
    async def toggle_mark(self) -> None:
        app = self.rabbit_app
        name = self.queue_name()
        if not name or app.broker is not self.broker:
            return
        scope = scope_for(self.broker)
        async with app.settings_lock:
            marks = app.settings.dead_letter_marks.copy()
            names = set(marks.get(scope, ()))
            if name in names:
                names.remove(name)
            else:
                names.add(name)
            if names:
                marks[scope] = sorted(names)
            else:
                marks.pop(scope, None)
            config = replace(app.settings, dead_letter_marks=marks)
            try:
                config.validate()
                if isinstance(self.broker, Broker):
                    await asyncio.to_thread(config.save, app.settings_path)
            except (OSError, ValueError) as exc:
                self.status(f"Could not save the queue mark. {exc}")
                return
            app.settings = config
        self.update_options(name)
        self.status("Queue marks updated.")

    @on(Select.Changed, "#dead-letter-destination")
    def route_changed(self) -> None:
        self.query_one("#dead-letter-route", Vertical).display = (
            self.query_one("#dead-letter-destination", Select).value == "chosen"
        )

    def available(self) -> bool:
        app = self.rabbit_app
        if app.broker is not self.broker or app.work_in_progress():
            self.status("Finish the active capture or export and check the broker connection.")
            return False
        return True

    @on(Button.Pressed, "#dead-letter-sample")
    @work(exclusive=True, group="dead-letter-sample")
    async def capture(self) -> None:
        if self.busy or not self.available():
            return
        try:
            limit = int(self.query_one("#dead-letter-limit", Input).value)
            if not 1 <= limit <= MAX_SAMPLE:
                raise ValueError
        except ValueError:
            self.status("Use a sample size from 1 to 100.")
            return
        name = self.queue_name()
        production = self.broker.production_risk
        accepted = await self.app.push_screen_wait(
            Question(
                "Snapshot production queue and requeue?" if production else "Snapshot and requeue?",
                f"Read up to {limit} messages from {terminal_text(name)}. "
                "Requeue can change order and delivery counts.",
                "Read snapshot",
            )
        )
        if not accepted or not self.available():
            return
        if self.broker.production_risk and not production:
            self.status("Production status changed. Review the snapshot again.")
            return
        self.busy = True
        self.queue_changed()
        self.status("Sampling the queue…")
        self.deliveries = ()
        self.rows = []
        self.show_sample()
        try:
            deliveries = await sample(self.broker, name, limit)
            rows = await asyncio.to_thread(
                inspect,
                deliveries,
                name,
                self.broker.vhost,
                self.rabbit_app.settings.mask_rules(),
                include_content=True,
            )
        except (BrokerError, ValueError) as exc:
            self.status(str(exc))
        else:
            self.deliveries, self.rows, self.sampled_queue = deliveries, rows, name
            self.show_sample()
            self.status(f"{len(rows)} sampled from {name}.")
        finally:
            self.busy = False
            self.queue_changed()

    def show_sample(self) -> None:
        groups = group(death for death, _ in self.rows)
        count = f"{len(groups)} {'group' if len(groups) == 1 else 'groups'}"
        self.query_one("#dead-letter-list-title", Label).update(
            f"Sampled messages · {count} · Space selects"
        )
        options = self.query_one("#dead-letter-list", SelectionList)
        options.clear_options()
        options.add_options(
            (terminal_text(f"#{number}  {group_label(death)}"), number)
            for death, numbers in groups
            for number in numbers
        )
        self.query_one("#dead-letter-detail", Static).update("")
        self.query_one("#dead-letter-results", Static).update("")
        self.query_one("#dead-letter-result-scroll").display = False
        if options.option_count:
            options.highlighted = 0

    @on(SelectionList.SelectionHighlighted, "#dead-letter-list")
    def detail(self, event: SelectionList.SelectionHighlighted) -> None:
        number = event.selection.value
        if not 1 <= number <= len(self.rows):
            return
        death, row = self.rows[number - 1]
        text = row["decoded_text"]
        if text is None:
            size = row["payload_size"]
            text = f"{size} bytes · {row['decode_status']}" if size is not None else "(hidden)"

        headers = (row["headers"] or "(hidden)")[:1024]
        display = f"{text}\n\n{group_label(death)}\nHeaders: {headers}"
        self.query_one("#dead-letter-detail", Static).update(
            terminal_text(display[:4096], multiline=True)
        )

    @on(Button.Pressed, "#dead-letter-review")
    @work(exclusive=True, group="dead-letter-replay")
    async def review(self) -> None:
        if self.busy or not self.available() or self.sampled_queue != self.queue_name():
            return
        move = self.query_one("#dead-letter-mode", Select).value == "move"
        chosen = self.query_one("#dead-letter-destination", Select).value == "chosen"
        target = (
            (
                self.query_one("#dead-letter-exchange", Input).value,
                self.query_one("#dead-letter-key", Input).value,
            )
            if chosen
            else None
        )
        try:
            rate = float(self.query_one("#dead-letter-rate", Input).value)
            if not 0.01 <= rate <= 100:
                raise ValueError("Use a rate from 0.01 to 100 messages/s.")
            items = replay_items(
                self.deliveries,
                (death for death, _ in self.rows),
                self.query_one("#dead-letter-list", SelectionList).selected,
                target,
            )
            topology = await load_snapshot(self.broker)
            if move:
                if not isinstance(self.broker, Broker):
                    raise BrokerError("Move is unavailable in the simulator.")
                if problem := move_problem(topology, self.sampled_queue):
                    raise BrokerError(problem)
            predicted = await asyncio.to_thread(preview, topology, items)
        except (BrokerError, ValueError) as exc:
            self.status(str(exc))
            return
        production = self.broker.production_risk
        operation = "Move" if move else "Copy"
        caution = (
            "Other messages may be requeued and reordered. An interrupted move can leave duplicates."
            if move
            else "Originals remain in the source queue."
        )
        count = f"{len(items)} {'message' if len(items) == 1 else 'messages'}"
        lines = [
            f"{self.broker.label} / {self.sampled_queue}",
            f"{operation} {count} at up to {rate:g}/s. {caution}",
            "",
            "Predicted destinations from current bindings",
        ]
        for item in items:
            names = predicted[item.number]
            lines.append(
                f"#{item.number}  {item.exchange or '(default)'} / {item.key or '(empty key)'}"
                f" → {', '.join(names) or 'No predicted queue'}"
            )
        accepted = await self.app.push_screen_wait(
            DeliveryReview(
                f"Confirm production replay · {operation}"
                if production
                else f"Replay · {operation}",
                terminal_text("\n".join(lines), multiline=True),
                confirm_label=f"{operation} messages",
            )
        )
        if not accepted or not self.available():
            return
        self.busy = True
        self.queue_changed()
        self.stop.clear()
        stop = self.query_one("#dead-letter-stop", Button)
        stop.disabled = False
        result_scroll = self.query_one("#dead-letter-result-scroll", VerticalScroll)
        result_scroll.display = True
        result_scroll.scroll_visible()
        results = self.query_one("#dead-letter-results", Static)
        outcomes: list[ReplayResult] = []
        results.update("")
        self.status(f"{operation} in progress…")

        def report(result: ReplayResult) -> None:
            outcomes.append(result)
            results.update("\n".join(f"#{item.number}  {item.status}" for item in outcomes))
            result_scroll.scroll_end(animate=False)

        try:
            await replay(
                self.broker,
                self.sampled_queue,
                items,
                move=move,
                rate=rate,
                report=report,
                production_confirmed=production,
                stop=self.stop,
            )
        except (BrokerError, ValueError) as exc:
            self.status(str(exc))
        else:
            self.status(f"{operation} {'stopped' if self.stop.is_set() else 'finished'}.")
            if move:
                self.deliveries = ()
                self.query_one("#dead-letter-list", SelectionList).deselect_all()
        finally:
            stop.disabled = True
            self.busy = False
            self.queue_changed()

    @on(Button.Pressed, "#dead-letter-stop")
    def stop_replay(self) -> None:
        self.stop.set()
        self.status("Stopping after the in-flight confirmation…")

    @on(Button.Pressed, "#dead-letter-close")
    def action_close(self) -> None:
        if not self.busy:
            self.dismiss()
