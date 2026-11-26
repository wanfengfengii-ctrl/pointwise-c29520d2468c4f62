import json
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.workday import require_equal
from tests.support import Desk, admission_body, departure_body, session_body


def run_reversal(desk):
    sid = "reversal-demo"
    session_path = f"/sessions/{sid}"
    reversal = f"{session_path}/reversal/r1"
    expected = {"expected_direction": {"entrance": "east", "exit": "west"}}
    completed = {
        "session_id": sid, "reversal_id": "r1", "status": "reversed",
        "direction": {"entrance": "west", "exit": "east"},
    }

    def call(status, method, path, body=None):
        received, payload = desk.call(method, path, body)
        require_equal((path, received), (path, status))
        return payload

    call(200, "POST", "/sessions", session_body(sid))
    call(404, "GET", reversal)
    call(409, "POST", reversal, {"expected_direction": completed["direction"]})
    body_a = admission_body("a1", session_id=sid)
    first = desk.lose_reply("/admissions", body_a)
    second = call(200, "POST", "/admissions", admission_body("a2", "丙", session_id=sid))
    back = admission_body("a3", session_id=sid, gate="west")
    with desk.hold_post("/admissions", admission_body("late", "乙", session_id=sid)) as release:
        with desk.unavailable("exit"):
            waiting = call(202, "POST", reversal, expected)
            require_equal(waiting, {"session_id": sid, "reversal_id": "r1", "status": "awaiting_clearance"})
        require_equal(release()[0], 409)
    desk.restart()
    before_read = desk.snapshot()
    require_equal(call(202, "GET", reversal), waiting)
    require_equal(desk.snapshot(), before_read)
    call(409, "POST", "/admissions", back)
    call(202, "POST", f"{session_path}/close")
    call(409, "POST", f"{session_path}/reversal/another", expected)
    require_equal(call(200, "POST", "/admissions", body_a), first)
    out_b = departure_body(second, "d2", session_id=sid)
    with desk.unavailable("entry"):
        second_exit = call(200, "POST", "/departures", out_b)
        require_equal(call(200, "POST", "/departures", out_b), second_exit)
    require_equal(call(202, "POST", reversal, expected), waiting)
    old_pending = call(200, "GET", f"{session_path}/pending")
    require_equal(old_pending["pending"], [first["ticket"]["ticket_id"]])
    out_a = departure_body(first, "d1", session_id=sid)
    first_exit = call(200, "POST", "/departures", out_a)
    require_equal(desk.lose_reply(reversal, expected), completed)
    desk.restart()
    require_equal(call(200, "GET", reversal), completed)
    require_equal(call(200, "POST", reversal, expected), completed)
    call(409, "POST", reversal, {"expected_direction": completed["direction"]})
    with desk.unavailable("entry"):
        call(409, "POST", "/admissions", {**body_a, "gate": "west"})
        returned = call(200, "POST", "/admissions", back)
        require_equal(call(200, "POST", "/admissions", back), returned)
    ticket = returned["ticket"]
    tickets = [item["ticket"]["ticket_id"] for item in (first, second, returned)]
    require_equal(len(set(tickets)), 3)
    require_equal((ticket["visitor_id"], ticket["entrance"], ticket["exit"], ticket["entry_sequence"]),
                  (first["ticket"]["visitor_id"], "west", "east", 3))
    require_equal(call(200, "POST", "/departures", out_a), first_exit)
    closing = call(409, "POST", f"{session_path}/close")
    require_equal(closing["pending"], [ticket["ticket_id"]])
    call(409, "POST", "/admissions", admission_body("after-close", session_id=sid, gate="west"))
    call(409, "POST", "/departures", departure_body(returned, "wrong", session_id=sid))
    call(409, "POST", "/departures", departure_body(returned, "d1", session_id=sid, gate="east"))
    returned_exit = call(200, "POST", "/departures", departure_body(returned, "d3", session_id=sid, gate="east"))
    summary = call(200, "POST", f"{session_path}/close")
    require_equal(summary["passage_count"], 3)
    rows = summary["lines"]
    require_equal([row["ticket_id"] for row in rows], tickets)
    require_equal([(row["entry_sequence"], row["exit_sequence"]) for row in rows], [(1, 2), (2, 1), (3, 3)])
    require_equal([row["admission"] for row in rows], [first, second, returned])
    require_equal([row["departure"] for row in rows], [first_exit, second_exit, returned_exit])
    require_equal([(row["entrance"], row["exit"]) for row in rows],
                  [("east", "west"), ("east", "west"), ("west", "east")])
    desk.restart()
    require_equal(call(200, "GET", f"{session_path}/summary"), summary)
    require_equal(call(200, "GET", reversal), completed)
    print(json.dumps({"waiting_for": old_pending["pending"], "reversal": completed,
                      "closure_was_waiting_for": closing["pending"], "summary": summary}, ensure_ascii=False))


def main():
    with TemporaryDirectory() as directory:
        with Desk(Path(directory)) as desk:
            run_reversal(desk)


if __name__ == "__main__":
    main()
