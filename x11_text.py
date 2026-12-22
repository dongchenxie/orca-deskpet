"""Offer UTF-8 text to one verified X11 window. Never use CLIPBOARD or PRIMARY."""

import select
import time


def window_for(d, pid, frame):
    from Xlib import X, Xatom, error

    root = d.screen().root
    clients = root.get_full_property(d.intern_atom("_NET_CLIENT_LIST"), Xatom.WINDOW)
    if not clients:
        raise ValueError("missing window list")
    matches = []
    for xid in clients.value:
        w = d.create_resource_object("window", xid)
        try:
            owner = w.get_full_property(d.intern_atom("_NET_WM_PID"), Xatom.CARDINAL)
            if (
                not owner
                or list(owner.value) != [pid]
                or "orca-ide" not in (w.get_wm_class() or ())
            ):
                continue
            g = w.get_geometry()
            pos = root.translate_coords(w, 0, 0)
            if (pos.x, pos.y, g.width, g.height) != frame:
                continue
            xdnd = w.get_full_property(d.intern_atom("XdndAware"), X.AnyPropertyType)
            if xdnd and xdnd.value[0] >= 5 and w.get_attributes().map_state == X.IsViewable:
                matches.append(w)
        except error.BadWindow:
            continue
    if len(matches) != 1:
        raise ValueError("missing or ambiguous window")
    return matches[0]


def drop_text(pid, text, locate):
    """Check geometry before offering and again before the single drop."""
    from Xlib import display

    d = display.Display()
    try:
        frame, point = locate()
        win = window_for(d, pid, frame)

        def unchanged():
            return locate() == (frame, point) and window_for(d, pid, frame).id == win.id

        transfer(d, win, point, text.encode("utf-8"), unchanged)
    finally:
        d.close()


def transfer(d, win, point, payload, unchanged):
    from Xlib import X, protocol

    x, y = point
    if not (0 <= x < 32768 and 0 <= y < 32768):
        raise ValueError("invalid drop position")
    selection = d.intern_atom("XdndSelection")
    if d.get_selection_owner(selection):
        raise ValueError("another drag in progress")
    source = d.screen().root.create_window(0, 0, 1, 1, 0, X.CopyFromParent)
    source.set_selection_owner(selection, X.CurrentTime)
    if d.get_selection_owner(selection) != source:
        raise ValueError("cannot own drag selection")
    formats = [
        d.intern_atom(key) for key in ("text/plain;charset=utf-8", "UTF8_STRING", "text/plain")
    ]
    copy = d.intern_atom("XdndActionCopy")

    def emit(kind, *words):
        win.send_event(
            protocol.event.ClientMessage(
                window=win, client_type=d.intern_atom(kind), data=(32, [source.id, *words])
            )
        )
        d.flush()

    dropped = False
    served = False
    emit("XdndEnter", 5 << 24, *formats)
    try:
        emit("XdndPosition", 0, x << 16 | y, X.CurrentTime, copy)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if not d.pending_events() and not select.select([d], [], [], 0.1)[0]:
                continue
            event = d.next_event()
            if event.type == X.SelectionClear:
                raise ValueError("drag interrupted")
            if event.type == X.SelectionRequest:
                # Chromium requests data before signalling acceptance. Do not
                # offer it to an unrelated client, including clipboard managers.
                if (
                    event.requestor.id != win.id
                    or event.selection != selection
                    or event.target not in formats
                    or not event.property
                ):
                    continue
                event.requestor.change_property(event.property, event.target, 8, payload)
                event.requestor.send_event(
                    protocol.event.SelectionNotify(
                        time=event.time,
                        requestor=event.requestor,
                        selection=selection,
                        target=event.target,
                        property=event.property,
                    )
                )
                d.flush()
                served = True
            elif event.type == X.ClientMessage and event.data[0] == 32:
                kind = d.get_atom_name(event.client_type)
                words = event.data[1]
                if words[0] != win.id:
                    continue
                if kind == "XdndFinished" and dropped:
                    return
                if kind != "XdndStatus" or dropped:
                    continue
                if not (words[1] & 1 and words[4] == copy and served):
                    # Chromium can reject the first position until dragover runs.
                    time.sleep(0.08)
                    emit("XdndPosition", 0, x << 16 | y, X.CurrentTime, copy)
                    continue
                if not unchanged() or d.get_selection_owner(selection) != source:
                    raise ValueError("target changed")
                dropped = True
                emit("XdndDrop", 0, X.CurrentTime, 0, 0)
        # After a drop, the caller verifies the actual contents even if the
        # XdndFinished event was lost. Never issue a second drop.
        if not dropped:
            raise ValueError("drop not accepted")
    finally:
        if not dropped:
            emit("XdndLeave", 0, 0, 0, 0)
