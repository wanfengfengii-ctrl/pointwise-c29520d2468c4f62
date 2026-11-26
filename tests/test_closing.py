from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from tests.support import DeskTestCase, admission_body


class ClosingTests(DeskTestCase):
    def setUp(self):
        super().setUp()
        self.open()

    def test_outstanding_ticket_joins_before_close(self):
        ticket = self.admit()
        self.assertEqual(self.expect(409, 'POST', '/sessions/S/close'), {
            'session_id': 'S', 'status': 'outstanding', 'paired': [], 'pending': ['S:1'],
        })
        self.desk.restart()
        self.expect(409, 'POST', '/admissions', admission_body('late', '乙'))
        self.assertEqual(self.admit(), ticket)
        departure = self.depart(ticket)
        summary = self.expect(200, 'POST', '/sessions/S/close')
        self.assertEqual(summary, {
            'session_id': 'S', 'passage_count': 1,
            'lines': [{
                'ticket_id': 'S:1', 'visitor_id': '甲', 'entrance': 'east', 'exit': 'west',
                'entry_sequence': 1, 'exit_sequence': 1, 'admission': ticket, 'departure': departure,
            }],
        })
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/summary'), summary)
        self.assertEqual(self.admit(), ticket)
        self.assertEqual(self.depart(ticket), departure)

    def test_late_first_admission(self):
        ticket = self.admit()
        with self.desk.hold_post('/admissions', admission_body('late', '乙')) as release:
            pending = self.expect(409, 'POST', '/sessions/S/close')
            self.assertEqual(pending['pending'], ['S:1'])
            self.assertEqual(release(), (409, {'error': 'admissions_stopped'}))
        self.depart(ticket)
        summary = self.expect(200, 'POST', '/sessions/S/close')
        self.assertEqual([line['ticket_id'] for line in summary['lines']], ['S:1'])

    def test_replay_after_stop(self):
        body = admission_body()
        committed = self.desk.lose_reply('/admissions', body)
        self.assertEqual(self.expect(409, 'POST', '/sessions/S/close')['pending'], ['S:1'])
        self.desk.restart()
        self.assertEqual(self.expect(200, 'POST', '/admissions', body), committed)
        self.expect(409, 'POST', '/admissions', admission_body(visitor_id='乙'))
        self.expect(409, 'POST', '/admissions', admission_body('late', '乙'))

    def test_close_unavailable(self):
        ticket = self.admit()
        with self.desk.unavailable('entry'):
            self.assertEqual(self.expect(202, 'POST', '/sessions/S/close'), {
                'session_id': 'S', 'status': 'awaiting_evidence',
            })
        second = self.admit('before-stop', '丙')
        with self.desk.unavailable('exit'):
            self.assertEqual(self.expect(202, 'POST', '/sessions/S/close'), {
                'session_id': 'S', 'status': 'awaiting_evidence',
            })
            self.expect(409, 'POST', '/admissions', admission_body('late', '乙'))
            self.assertEqual(self.admit(), ticket)
            self.expect(404, 'GET', '/sessions/S/summary')
        self.depart(second, 'd2')
        pending = self.expect(409, 'POST', '/sessions/S/close')
        self.assertEqual(pending['pending'], ['S:1'])
        self.assertEqual(pending['paired'], [{'ticket_id': 'S:2', 'entry_sequence': 2, 'exit_sequence': 1}])
        self.depart(ticket, 'd1')
        self.assertEqual(self.expect(200, 'POST', '/sessions/S/close')['passage_count'], 2)

    def test_summary_before_filing(self):
        self.expect(404, 'GET', '/sessions/S/summary')
        ticket = self.admit()
        self.expect(409, 'POST', '/sessions/S/close')
        self.expect(404, 'GET', '/sessions/S/summary')
        self.depart(ticket)
        self.expect(404, 'GET', '/sessions/S/summary')
        summary = self.expect(200, 'POST', '/sessions/S/close')
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/summary'), summary)

    def test_numeric_summary_order(self):
        admissions = [self.admit(f'a{index}', f'visitor-{index}') for index in range(1, 13)]
        departures = {}
        for number, admission in enumerate(reversed(admissions), 1):
            result = self.depart(admission, f'd{number}')
            departures[admission['ticket']['ticket_id']] = result
        summary = self.expect(200, 'POST', '/sessions/S/close')
        self.assertEqual(summary['passage_count'], 12)
        self.assertEqual([row['entry_sequence'] for row in summary['lines']], list(range(1, 13)))
        self.assertEqual([row['exit_sequence'] for row in summary['lines']], list(range(12, 0, -1)))
        for index, row in enumerate(summary['lines'], 1):
            self.assertEqual(row['ticket_id'], f'S:{index}')
            self.assertEqual(row['admission'], admissions[index - 1])
            self.assertEqual(row['departure'], departures[f'S:{index}'])
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/summary'), summary)

    def test_close_replay(self):
        ticket = self.admit()
        self.depart(ticket)
        committed = self.desk.lose_reply('/sessions/S/close')
        self.assertEqual(committed['passage_count'], 1)
        self.assertEqual(committed['lines'][0]['ticket_id'], 'S:1')
        self.desk.restart()
        with self.desk.unavailable('exit'):
            self.assertEqual(self.expect(200, 'POST', '/sessions/S/close'), committed)
            self.assertEqual(self.expect(200, 'GET', '/sessions/S/summary'), committed)

    def test_concurrent_close_replays_same_summary(self):
        ticket = self.admit()
        departure = self.depart(ticket)
        start = Barrier(2)

        def close_at_barrier():
            start.wait(timeout=5)
            return self.desk.call('POST', '/sessions/S/close')

        with ThreadPoolExecutor(max_workers=2) as pool:
            left = pool.submit(close_at_barrier)
            right = pool.submit(close_at_barrier)
            first, second = left.result(timeout=10), right.result(timeout=10)
        self.assertEqual(first, second)
        status, summary = first
        self.assertEqual(status, 200)
        self.assertEqual(summary['passage_count'], 1)
        self.assertEqual(summary['lines'][0]['admission'], ticket)
        self.assertEqual(summary['lines'][0]['departure'], departure)
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/summary'), summary)

    def test_frozen_empty_summary(self):
        expected = {'session_id': 'S', 'passage_count': 0, 'lines': []}
        self.assertEqual(self.expect(200, 'POST', '/sessions/S/close'), expected)
        self.desk.restart()
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/summary'), expected)
        self.assertEqual(self.expect(200, 'POST', '/sessions/S/close'), expected)
        self.expect(409, 'POST', '/admissions', admission_body())

    def test_unknown_summary(self):
        self.expect(404, 'GET', '/sessions/T/summary')
        self.expect(404, 'POST', '/sessions/T/close')

    def test_user_data_preserved(self):
        empty = self.expect(200, 'POST', '/sessions/S/close')
        self.open('T')
        ticket = self.admit('custom', '自办访客', session_id='T')
        departure = self.depart(ticket, 'custom', session_id='T')
        summary = self.expect(200, 'POST', '/sessions/T/close')
        self.open('U')
        waiting = self.admit(session_id='U')
        for _ in range(2):
            self.desk.restart()
            self.assertEqual(self.expect(200, 'GET', '/sessions/S/summary'), empty)
            self.assertEqual(self.expect(200, 'GET', '/sessions/T/summary'), summary)
            self.assertEqual(self.admit('custom', '自办访客', session_id='T'), ticket)
            self.assertEqual(self.depart(ticket, 'custom', session_id='T'), departure)
            self.assertEqual(self.admit(session_id='U'), waiting)
            self.assertEqual(self.expect(200, 'GET', '/sessions/U/pending')['pending'], ['U:1'])
