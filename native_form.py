"""Submit a reviewed answer via Orca's own visible Bot Item form on Linux.
No keyboard simulation, private RPC, tokens, clipboard or automatic retry.
"""

import json
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path

from orca_state import Notice, Question, _bot_id, _number


def clean(s):
    return " ".join(s.split())


def words_for(n, answers):
    if not n.questions or len(answers) != len(n.questions):
        raise ValueError("questions")
    lines = []
    for q, (indices, extra) in zip(n.questions, answers):
        if (
            not q.options
            or not isinstance(extra, str)
            or any(c in extra for c in "\r\n\0\u2028\u2029")
        ):
            raise ValueError("invalid answer")
        if any(type(i) is not int or not 0 <= i < len(q.options) for i in indices):
            raise ValueError("index")
        if list(indices) != sorted(set(indices)) or len(set(q.options)) != len(q.options):
            raise ValueError("duplicate")
        parts = [q.options[i] for i in indices]
        if extra.strip():
            parts.append(extra.strip())
        if not parts or (len(parts) != 1 and not q.multi):
            raise ValueError("empty or incompatible")
        line = ", ".join(parts)
        if len(answers) > 1:
            line = q.prompt.splitlines()[0].strip() + " → " + line
        lines.append(line)
    words = "\n".join(lines)
    if len(words) > 7900:
        raise ValueError("too long")
    return words


def children(node):
    for i in range(node.get_child_count()):
        child = node.get_child_at_index(i)
        if child is not None:
            yield child


def walk(root):
    stack = [root]
    total = 0
    while stack:
        obj = stack.pop()
        total += 1
        if total > 24000:
            raise ValueError("unexpected tree size")
        yield obj
        stack.extend(reversed(list(children(obj))))


def ancestor(node, tag):
    for _ in range(36):
        node = node.get_parent()
        if not node:
            break
        if node.get_attributes().get("tag") == tag or node.get_role_name() == tag:
            return node


def unique(seq):
    seq = list(seq)
    if len(seq) != 1:
        raise ValueError("ambiguous control")
    return seq[0]


def name(node):
    return clean(node.get_name() or "")


def find_form(root, n, q):
    # Limit answer controls to one question in one item fieldset in the Orca app.
    heading = clean("#" + n.route[2] + " " + n.title)
    heads = [
        node for node in walk(root) if node.get_role_name() == "heading" and name(node) == heading
    ]
    if not heads:
        return None
    field = ancestor(unique(heads), "fieldset")
    if field is None:
        return None
    groups = [
        node
        for node in walk(field)
        if node.get_role_name() in ("panel", "grouping") and name(node) == clean(q.prompt)
    ]
    if not groups:
        return None
    group = unique(groups)
    article = ancestor(group, "article")
    if article is None:
        return None
    nodes = list(walk(group))
    controls = [w for w in nodes if w.get_role_name() in ("push button", "toggle button")]
    # Orca numbers the recommended choice first. Keep our returned list in API order.
    order = sorted(range(len(q.options)), key=lambda i: i != q.recommended)
    ranks = {i: str(rank) for rank, i in enumerate(order, 1)}
    options = []
    for i, option in enumerate(q.options):
        matches = []
        for btn in controls:
            leaves = [name(c) for c in walk(btn) if c.get_role_name() == "static"]
            if leaves[:2] == [ranks[i], clean(option)]:
                matches.append(btn)
        options.append(unique(matches))
    entry = unique(
        w
        for w in nodes
        if w.get_role_name() == "entry" and w.get_attributes().get("tag") == "textarea"
    )
    return options, entry, controls


def request_document(root):
    # Chromium may only expose an application and a frame to a new AT-SPI client.
    root.clear_cache()
    for frame in children(root):
        frame.clear_cache()
        frame.get_attributes()
        frame.get_relation_set()


def wait_document(root, pump):
    request_document(root)
    for delay in (0, 0.08, 0.14, 0.24, 0.35, 0.5, 0.65, 0.8):
        if delay:
            pump(delay)
        root.clear_cache()
        if any(w.get_role_name() == "document web" and w.get_child_count() for w in walk(root)):
            return
    raise ValueError("missing web document")


class ExistingDraft(ValueError):
    pass


class Desktop:
    def __init__(self):
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi, GLib

        self.a = Atspi
        self.glib = GLib
        self.final_action = False
        self.attempted = False
        Atspi.init()
        self.root = unique(w for w in children(Atspi.get_desktop(0)) if w.get_name() == "orca-ide")
        exe = Path("/proc", str(self.root.get_process_id()), "exe").resolve().name
        if exe != "orca-ide":
            raise ValueError("different application")
        wait_document(self.root, self.pump)

    def pump(self, delay):
        loop = self.glib.MainLoop()
        self.glib.timeout_add(round(delay * 1000), loop.quit)
        loop.run()

    def lookup(self, n, q):
        try:
            self.root.clear_cache()
            return find_form(self.root, n, q)
        except (ValueError, self.glib.Error):
            # React can briefly expose only some controls. Never act on a partial match.
            return None

    def get(self, n, q, open_item=False):
        form = self.lookup(n, q)
        if form:
            return form
        if open_item:
            # Only after a human click on Send. This can bring Orca to the foreground.
            subprocess.run(
                ["gio", "open", "orca://bot/" + n.route[1] + "?botItem=" + n.route[2]],
                check=True,
                timeout=5,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            request_document(self.root)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            self.pump(0.16)
            form = self.lookup(n, q)
            if form:
                return form
        raise ValueError("missing form")

    def enabled(self, node):
        node.clear_cache()
        states = node.get_state_set()
        st = self.a.StateType
        return states.contains(st.ENABLED) and not states.contains(st.DEFUNCT)

    def press(self, node):
        if not self.enabled(node):
            raise ValueError("disabled")
        action = unique(
            i for i in range(node.get_n_actions()) if node.get_action_name(i) == "press"
        )
        if self.final_action:
            # From here even a transport error could mean Orca accepted the click.
            self.attempted = True
        if not node.do_action(action):
            raise ValueError("refused")

    def checked(self, node):
        node.clear_cache()
        state = node.get_state_set()
        return any(state.contains(s) for s in (self.a.StateType.PRESSED, self.a.StateType.CHECKED))

    def read(self, entry):
        # Accessible.get_text() returns the interface. Explicitly use Text for offsets.
        return self.a.Text.get_text(entry, 0, -1)

    def drop_location(self, n, q, entry):
        # Validate the actual DOM element at the point, not just a bounding box.
        self.pump(0.02)
        form = self.lookup(n, q)
        if not form or form[1] != entry or any(self.checked(b) for b in form[0]):
            raise ValueError("different form")
        st = self.a.StateType
        if not self.enabled(entry) or not all(
            entry.get_state_set().contains(s) for s in (st.EDITABLE, st.SHOWING, st.VISIBLE)
        ):
            raise ValueError("unavailable input")
        if self.read(entry) != "":
            raise ExistingDraft("existing draft")
        frame = ancestor(entry, "frame")
        doc = ancestor(entry, "document web")
        coord = self.a.CoordType.SCREEN
        if not frame or not doc:
            raise ValueError("missing container")
        bounds = frame.get_extents(coord)
        r = entry.get_extents(coord)
        x, y = r.x + r.width // 2, r.y + r.height // 2
        if (
            r.width < 4
            or r.height < 4
            or not bounds.x <= x < bounds.x + bounds.width
            or not bounds.y <= y < bounds.y + bounds.height
            or doc.get_accessible_at_point(x, y, coord) != entry
        ):
            raise ValueError("unsafe drop position")
        return (bounds.x, bounds.y, bounds.width, bounds.height), (x, y)

    def fill(self, n, q, entry, extra):
        current = self.read(entry)
        if current:
            # A previous attempt may have filled this exact answer. Never append
            # to it or replace a different native draft.
            if current == extra and not q.multi and len(n.questions) == 1:
                return
            raise ExistingDraft("existing draft")
        if not extra:
            return
        if "EditableText" not in entry.get_interfaces():
            # Chromium exposes Text and EDITABLE but no AT-SPI text writer.
            from x11_text import drop_text

            drop_text(self.root.get_process_id(), extra, lambda: self.drop_location(n, q, entry))
        elif not entry.set_text_contents(extra):
            raise ValueError("input not supported")


def wait_for_state(ui, n, q, extra, selected, labels=()):
    """Poll React's accessibility updates. Never repeat an edit or button press."""
    expected = set(selected)
    end = time.monotonic() + 2
    for pause in (0, 0.05, 0.08, 0.12, 0.2, 0.3, 0.4, 0.5):
        if pause:
            ui.pump(pause)
        if time.monotonic() > end:
            break
        options, entry, buttons = ui.get(n, q)
        text = ui.read(entry)
        checked = {i for i, b in enumerate(options) if ui.checked(b)}
        if text not in ("", extra) or not checked.issubset(expected):
            return None
        if text != extra or checked != expected:
            continue
        if not labels:
            return options
        matches = [b for b in buttons if name(b) in labels]
        if matches:
            target = unique(matches)
            if ui.enabled(target):
                return target
    return None


def submit(n, answers, ui, fresh, verified):
    words = words_for(n, answers)
    if (
        len(n.route) != 3
        or n.route[0] != "bot"
        or not _bot_id(n.route[1])
        or not _number(n.route[2])
        or not fresh(n)
    ):
        return "changed"
    for step, (q, (indices, extra)) in enumerate(zip(n.questions, answers)):
        options, entry, _ = ui.get(n, q, open_item=step == 0)
        if not fresh(n):
            return "changed"
        if any(ui.checked(b) for b in options):
            return "draft"
        extra = extra.strip()
        ui.fill(n, q, entry, extra)
        if q.multi:
            if extra and indices:
                options = wait_for_state(ui, n, q, extra, ())
                if options is None:
                    return "draft"
            for offset, idx in enumerate(indices):
                ui.press(options[idx])
                if offset + 1 < len(indices):
                    options = wait_for_state(ui, n, q, extra, indices[: offset + 1])
                    if options is None:
                        return "draft"
        if extra or q.multi:
            if q.multi:
                labels = (
                    ("Next", "下一步", "下一题", "下一題")
                    if step + 1 < len(answers)
                    else ("Send", "发送", "傳送", "送出")
                )
            else:
                labels = ("Send answer", "发送回答", "发送答案", "傳送回答", "送出答案", "傳送答案")
            target = wait_for_state(ui, n, q, extra, indices, labels)
            if target is None:
                return "draft"
        else:
            target = options[indices[0]]
        if not fresh(n):
            return "changed"
        if extra:
            # The user could have edited the native draft during the CLI lookup.
            ui.pump(0.02)
            options, current, buttons = ui.get(n, q)
            if (
                current != entry
                or ui.read(current) != extra
                or target not in buttons
                or {i for i, b in enumerate(options) if ui.checked(b)} != set(indices)
            ):
                return "draft"
        # Single-choice buttons may immediately submit. Never automatically click twice.
        ui.final_action = step + 1 == len(answers)
        ui.press(target)
    return wait_receipt(n, words, verified)


def wait_receipt(n, words, verified):
    for pause in (0.3, 0.7, 1.4, 2.5):
        time.sleep(pause)
        if verified(n, words):
            return "sent"
    return "unknown"


def deliver(n, answers, fresh, verified):
    try:
        ui = Desktop()
    except Exception:
        return "no_form"
    try:
        return submit(n, answers, ui, fresh, verified)
    except ExistingDraft:
        return "draft"
    except Exception:
        if not ui.attempted:
            return "not_sent"
        # The last action might have reached Orca. Only poll for its receipt.
        return wait_receipt(n, words_for(n, answers), verified)


def accessible():
    """Check that Orca exposes a document, without opening items or editing controls."""
    try:
        probe = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--probe"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return probe.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def send(n, answers):
    # Isolate AT-SPI in a short-lived process. No content in argv or log files.
    try:
        payload = json.dumps([asdict(n), answers], ensure_ascii=False)
        proc = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve())],
            check=False,
            input=payload,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=42,
        )
        result = proc.stdout.strip()
        if proc.returncode == 0 and result in (
            "sent",
            "changed",
            "unknown",
            "draft",
            "no_form",
            "not_sent",
        ):
            return result
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    # A timeout or a lost child process does not rule out a completed submission.
    from receipt import verified

    try:
        if verified(n, words_for(n, answers)):
            return "sent"
    except ValueError:
        pass
    return "unknown"


if __name__ == "__main__":
    import resource

    from receipt import fresh, verified

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.argv[1:] == ["--probe"]:
        try:
            Desktop()
        except Exception:
            sys.exit(1)
        sys.exit(0)

    def load_question(row):
        row["options"] = tuple(row["options"])
        row["details"] = tuple(row.get("details", ()))
        return Question(**row)

    try:
        notice, answers = json.load(sys.stdin)
        notice["questions"] = tuple(load_question(q) for q in notice["questions"])
        notice["route"] = tuple(notice["route"])
        print(deliver(Notice(**notice), answers, fresh, verified))
    except Exception:
        print("unknown")
