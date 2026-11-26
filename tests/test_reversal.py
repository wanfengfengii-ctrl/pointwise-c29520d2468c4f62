"""Regressions for the direction reversal workflow."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from tests.support import DeskTestCase, admission_body, departure_body


REVERSAL = '/sessions/S/reversal/r1'
EXPECTED = {'expected_direction': {'entrance': 'east', 'exit': 'west'}}
COMPLETED = {
    'session_id': 'S', 'reversal_id': 'r1', 'status': 'reversed',
    'direction': {'entrance': 'west', 'exit': 'east'},
}
WAITING = {'session_id': 'S', 'reversal_id': 'r1', 'status': 'awaiting_clearance'}


class ReversalValidationTests(DeskTestCase):
    def setUp(self):
        super().setUp()
        self.open()

    def test_reversal_request_validation(self):
        bad_bodies = (
            {},
            {'direction': EXPECTED['expected_direction']},
            {'expected_direction': {'entrance': 'east'}},
            {'expected_direction': {'entrance': 'east', 'exit': 'east'}},
            {'expected_direction': 'not-a-direction'},
            {'expected_direction': {'entrance': 'east', 'exit': 409}},
        )
        for body in bad_bodies:
            with self.subTest(body=body):
                self.expect(400, 'POST', REVERSAL, body)
        self.expect(404, 'GET', REVERSAL)
        # Well-formed directions that do not match the opening are conflicts.
        for body in (
            {'expected_direction': {'entrance': 'west', 'exit': 'east'}},
            {'expected_direction': {'entrance': 'east', 'exit': 'north'}},
        ):
            with self.subTest(body=body):
                self.expect(409, 'POST', REVERSAL, body)
        self.expect(404, 'GET', REVERSAL)

    def test_unknown_session_and_identifier(self):
        self.expect(404, 'GET', '/sessions/T/reversal/r1')
        self.expect(404, 'POST', '/sessions/T/reversal/r1', EXPECTED)
        self.expect(404, 'GET', '/sessions/S/reversal/bad/id')
        self.expect(400, 'GET', '/sessions/bad!id/reversal/r1')

    def test_single_reversal_per_session(self):
        # An empty session has nothing to clear, so the reversal finishes at once.
        self.assertEqual(self.expect(200, 'POST', REVERSAL, EXPECTED), COMPLETED)
        # A second application id can never take over.
        self.expect(409, 'POST', '/sessions/S/reversal/other', EXPECTED)
        self.expect(409, 'POST', REVERSAL, {
            'expected_direction': {'entrance': 'west', 'exit': 'east'},
        })
        self.assertEqual(self.expect(200, 'GET', REVERSAL), COMPLETED)
        self.expect(404, 'GET', '/sessions/S/reversal/other')


class ReversalLifecycleTests(DeskTestCase):
    def setUp(self):
        super().setUp()
        self.open()

    def _clear_old_direction(self):
        first = self.admit('a1', '甲')
        second = self.admit('a2', '丙')
        self.depart(second, 'd2')
        self.depart(first, 'd1')
        return first, second

    def test_acceptance_stops_old_first_issue_with_exit_offline(self):
        self.admit('a1', '甲')
        with self.desk.hold_post('/admissions', admission_body('late', '乙')) as release:
            with self.desk.unavailable('exit'):
                self.assertEqual(self.expect(202, 'POST', REVERSAL, EXPECTED), WAITING)
                # The stop is durable on the entrance port even without the peer.
                self.assertEqual(release(), (409, {'error': 'admissions_stopped'}))
        self.expect(409, 'POST', '/admissions', admission_body('another', '乙'))
        self.assertEqual(self.expect(202, 'GET', REVERSAL), WAITING)

    def test_completion_requires_full_clearance(self):
        first = self.admit('a1', '甲')
        self.admit('a2', '丙')
        self.expect(202, 'POST', REVERSAL, EXPECTED)
        self.desk.restart()
        self.assertEqual(self.expect(202, 'POST', REVERSAL, EXPECTED), WAITING)
        pending = self.expect(200, 'GET', '/sessions/S/pending')
        self.assertEqual(set(pending['pending']), {'S:1', 'S:2'})

        self.expect(
            200, 'POST', '/departures', departure_body(self.admit('a2', '丙'), 'd2'),
        )
        self.assertEqual(self.expect(202, 'POST', REVERSAL, EXPECTED), WAITING)
        self.depart(first, 'd1')
        completed = self.expect(200, 'POST', REVERSAL, EXPECTED)
        self.assertEqual(completed, COMPLETED)
        self.assertEqual(self.expect(200, 'GET', REVERSAL), COMPLETED)
        self.desk.restart()
        self.assertEqual(self.expect(200, 'GET', REVERSAL), COMPLETED)
        self.assertEqual(self.expect(200, 'POST', REVERSAL, EXPECTED), COMPLETED)
        # Replays keep the original departure receipt.
        self.assertEqual(
            self.expect(200, 'POST', '/departures', departure_body(first, 'd1')),
            self.expect(200, 'POST', '/departures', departure_body(first, 'd1')),
        )

    def test_replay_after_lost_completion_reply(self):
        self._clear_old_direction()
        completed = self.desk.lose_reply(REVERSAL, EXPECTED)
        self.assertEqual(completed, COMPLETED)
        self.desk.restart()
        self.assertEqual(self.expect(200, 'GET', REVERSAL), COMPLETED)
        self.assertEqual(self.expect(200, 'POST', REVERSAL, EXPECTED), COMPLETED)

    def test_old_exit_works_while_entrance_offline(self):
        first, second = self._clear_old_direction()
        self.expect(200, 'POST', REVERSAL, EXPECTED)
        out_second = departure_body(second, 'd2')
        with self.desk.unavailable('entry'):
            committed = self.expect(200, 'POST', '/departures', out_second)
            self.assertEqual(self.expect(200, 'POST', '/departures', out_second), committed)
        self.assertEqual(
            self.expect(200, 'POST', '/departures', out_second)['departure']['exit_sequence'],
            committed['departure']['exit_sequence'],
        )

    def test_new_entrance_independent_with_entrance_offline(self):
        first, _ = self._clear_old_direction()
        self.expect(200, 'POST', REVERSAL, EXPECTED)
        back = admission_body('a3', session_id='S', gate='west')
        with self.desk.unavailable('entry'):
            returned = self.expect(200, 'POST', '/admissions', back)
            self.assertEqual(self.expect(200, 'POST', '/admissions', back), returned)
        ticket = returned['ticket']
        self.assertEqual(
            (ticket['entrance'], ticket['exit'], ticket['entry_sequence']),
            ('west', 'east', 3),
        )
        # Old request ids cannot be re-used from the other port.
        self.expect(409, 'POST', '/admissions', {**admission_body('a1'), 'gate': 'west'})
        # Old receipts remain retrievable at the original entrance.
        self.assertEqual(self.expect(200, 'POST', '/admissions', admission_body('a1', '甲')), first)
        # The return ticket clears at the new exit.
        returned_exit = self.expect(
            200, 'POST', '/departures', departure_body(returned, 'd3', gate='east'),
        )
        self.assertEqual(returned_exit['departure']['exit_sequence'], 3)

    def test_request_scopes_are_separate_per_action(self):
        self._clear_old_direction()
        self.expect(200, 'POST', REVERSAL, EXPECTED)
        # An admission request id reused as a departure id is a distinct scope.
        back = self.expect(200, 'POST', '/admissions', admission_body('d1', '甲', gate='west'))
        self.assertEqual(back['ticket']['entry_sequence'], 3)
        self.expect(
            200, 'POST', '/departures', departure_body(back, 'a1', gate='east'),
        )

    def test_concurrent_applications_share_one_reversal(self):
        self._clear_old_direction()
        start = Barrier(2)

        def post_at_barrier():
            start.wait(timeout=5)
            return self.desk.call('POST', REVERSAL, EXPECTED)

        with ThreadPoolExecutor(max_workers=2) as pool:
            left = pool.submit(post_at_barrier)
            right = pool.submit(post_at_barrier)
            first, second = left.result(timeout=10), right.result(timeout=10)
        results = [payload for status, payload in (first, second)]
        # No error may escape, and every accepted answer is the same reversal.
        self.assertTrue(all(status in (200, 409) for status, _ in (first, second)))
        self.assertTrue(all(result == COMPLETED or 'reversal_id_conflict' in result.get('error', '')
                            for result in results))
        self.assertEqual(self.expect(200, 'GET', REVERSAL), COMPLETED)
        # A distinct application id can never open a second reversal.
        self.expect(409, 'POST', '/sessions/S/reversal/other', EXPECTED)


class ReversalClosingTests(DeskTestCase):
    def setUp(self):
        super().setUp()
        self.open()

    def test_close_waits_for_pending_reversal(self):
        self.admit('a1', '甲')
        self.expect(202, 'POST', REVERSAL, EXPECTED)
        self.assertEqual(self.expect(202, 'POST', '/sessions/S/close'), {
            'session_id': 'S', 'status': 'awaiting_evidence',
        })
        # The closing stop cannot be hijacked by another reversal application.
        self.expect(409, 'POST', '/sessions/S/reversal/other', EXPECTED)
        self.expect(404, 'GET', '/sessions/S/summary')

    def test_close_blocks_new_entrance_then_files_both_directions(self):
        first = self.admit('a1', '甲')
        second = self.admit('a2', '丙')
        self.depart(second, 'd2')
        self.depart(first, 'd1')
        self.expect(200, 'POST', REVERSAL, EXPECTED)
        back = self.expect(200, 'POST', '/admissions', admission_body('a3', '甲', gate='west'))

        decision = self.expect(409, 'POST', '/sessions/S/close')
        self.assertEqual(decision['pending'], ['S:3'])
        self.expect(409, 'POST', '/admissions', admission_body('after', '乙', gate='west'))

        self.expect(200, 'POST', '/departures', departure_body(back, 'd3', gate='east'))
        summary = self.expect(200, 'POST', '/sessions/S/close')
        self.assertEqual(summary['passage_count'], 3)
        self.assertEqual(
            [(line['ticket_id'], line['entrance'], line['exit']) for line in summary['lines']],
            [('S:1', 'east', 'west'), ('S:2', 'east', 'west'), ('S:3', 'west', 'east')],
        )
        self.assertEqual(
            [line['exit_sequence'] for line in summary['lines']], [2, 1, 3],
        )
        self.desk.restart()
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/summary'), summary)
        # Reversal receipts remain available after the session is archived.
        self.assertEqual(self.expect(200, 'GET', REVERSAL), COMPLETED)
        self.expect(409, 'POST', '/sessions/S/reversal/other', EXPECTED)

    def test_pending_view_merges_both_directions(self):
        first = self.admit('a1', '甲')
        second = self.admit('a2', '丙')
        self.depart(first, 'd1')
        self.depart(second, 'd2')
        self.expect(200, 'POST', REVERSAL, EXPECTED)
        returned = self.expect(200, 'POST', '/admissions', admission_body('a3', '甲', gate='west'))
        view = self.expect(200, 'GET', '/sessions/S/pending')
        self.assertEqual(view['status'], 'outstanding')
        self.assertEqual(view['pending'], ['S:3'])
        self.assertEqual(view['paired'], [
            {'ticket_id': 'S:1', 'entry_sequence': 1, 'exit_sequence': 1},
            {'ticket_id': 'S:2', 'entry_sequence': 2, 'exit_sequence': 2},
        ])
        self.expect(200, 'POST', '/departures', departure_body(returned, 'd3', gate='east'))
        ready = self.expect(200, 'GET', '/sessions/S/pending')
        self.assertEqual(ready['status'], 'ready')
        self.assertEqual(ready['paired'], [
            {'ticket_id': 'S:1', 'entry_sequence': 1, 'exit_sequence': 1},
            {'ticket_id': 'S:2', 'entry_sequence': 2, 'exit_sequence': 2},
            {'ticket_id': 'S:3', 'entry_sequence': 3, 'exit_sequence': 3},
        ])

    def test_close_evidence_unavailable_returns_202(self):
        ticket = self.admit('a1', '甲')
        self.depart(ticket, 'd1')
        self.expect(200, 'POST', REVERSAL, EXPECTED)
        back = self.expect(200, 'POST', '/admissions', admission_body('a3', '甲', gate='west'))
        with self.desk.unavailable('exit'):
            self.assertEqual(self.expect(202, 'POST', '/sessions/S/close'), {
                'session_id': 'S', 'status': 'awaiting_evidence',
            })
            # The active entrance's own store is gone: requests are retryable,
            # never silently accepted.
            self.expect(503, 'POST', '/admissions', admission_body('late', '乙', gate='west'))
        # Once the port returns, the propagated stop rejects first issues.
        self.expect(409, 'POST', '/admissions', admission_body('still-late', '乙', gate='west'))
        self.expect(200, 'POST', '/departures', departure_body(back, 'd3', gate='east'))
        self.assertEqual(self.expect(200, 'POST', '/sessions/S/close')['passage_count'], 2)
