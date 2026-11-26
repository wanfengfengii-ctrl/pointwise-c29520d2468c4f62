from tests.support import DeskTestCase, admission_body, departure_body


class VisitTests(DeskTestCase):
    def setUp(self):
        super().setUp()
        self.open()

    def test_reverse_exit_order(self):
        first = self.admit('a1', '甲')
        second = self.admit('a2', '丙')
        result = self.depart(second, 'd2')
        self.assertEqual(first['ticket']['ticket_id'], 'S:1')
        self.assertEqual(second['ticket']['ticket_id'], 'S:2')
        self.assertEqual(result['departure']['ticket_id'], 'S:2')
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/pending'), {
            'session_id': 'S', 'status': 'outstanding',
            'paired': [{'ticket_id': 'S:2', 'entry_sequence': 2, 'exit_sequence': 1}],
            'pending': ['S:1'],
        })

    def test_same_visitor_distinct_tickets(self):
        first = self.admit('a1', '甲')
        second = self.admit('a2', '甲')
        self.assertNotEqual(first['ticket']['ticket_id'], second['ticket']['ticket_id'])
        self.depart(second, 'd2')
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/pending')['pending'], ['S:1'])
        self.depart(first, 'd1')
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/pending')['pending'], [])
        self.assertEqual(self.desk.exit_count('S'), 2)

    def test_pending_unknown(self):
        self.expect(404, 'GET', '/sessions/T/pending')

    def test_pending_unavailable(self):
        self.admit()
        for side in ('entry', 'exit'):
            with self.subTest(side=side):
                with self.desk.unavailable(side):
                    self.assertEqual(self.expect(202, 'GET', '/sessions/S/pending'), {
                        'session_id': 'S', 'status': 'awaiting_evidence',
                    })
                self.assertEqual(self.expect(200, 'GET', '/sessions/S/pending')['pending'], ['S:1'])

    def test_pending_read_only(self):
        self.admit()
        snapshot = self.desk.snapshot()
        self.expect(200, 'GET', '/sessions/S/pending')
        with self.desk.unavailable('exit'):
            self.expect(202, 'GET', '/sessions/S/pending')
        self.expect(404, 'GET', '/sessions/T/pending')
        self.assertEqual(self.desk.snapshot(), snapshot)
        self.assertEqual(self.admit('next')['ticket']['entry_sequence'], 2)

    def test_foreign_ticket(self):
        self.open('T')
        original = self.admit()
        outcome = self.expect(409, 'POST', '/departures', departure_body(original, session_id='T'))
        self.assertEqual(outcome, {'error': 'wrong_ticket_session'})
        self.assertEqual(self.desk.exit_count('S'), 0)
        self.assertEqual(self.desk.exit_count('T'), 0)
        self.assertEqual(self.depart(original)['departure']['exit_sequence'], 1)

    def test_wrong_exit(self):
        original = self.admit()
        rejected = self.expect(409, 'POST', '/departures', departure_body(original, gate='east'))
        self.assertEqual(rejected, {'error': 'wrong_exit'})
        self.assertEqual(self.desk.exit_count('S'), 0)
        self.assertEqual(self.depart(original)['departure']['exit_sequence'], 1)

    def test_invalid_ticket_proof(self):
        original = self.admit()
        proof = original['proof']
        altered = proof[:-1] + ('0' if proof[-1] != '0' else '1')
        for bad_proof in (altered, 'bad', '非签发凭据'):
            body = {**departure_body(original), 'proof': bad_proof}
            rejected = self.expect(409, 'POST', '/departures', body)
            self.assertEqual(rejected, {'error': 'invalid_ticket_proof'})
        self.assertEqual(self.desk.exit_count('S'), 0)
        self.depart(original)

    def test_recover_admission(self):
        body = admission_body()
        committed = self.desk.lose_reply('/admissions', body)
        self.assertEqual(committed['ticket']['ticket_id'], 'S:1')
        self.assertEqual(committed['ticket']['entry_sequence'], 1)
        self.desk.restart()
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/pending')['pending'], ['S:1'])
        recovered = self.expect(200, 'POST', '/admissions', body)
        self.assertEqual(recovered, committed)
        self.assertEqual(self.depart(recovered)['departure']['ticket_id'], 'S:1')
        view = self.expect(200, 'GET', '/sessions/S/pending')
        self.assertEqual(view['paired'], [{'ticket_id': 'S:1', 'entry_sequence': 1, 'exit_sequence': 1}])
        self.assertEqual(view['pending'], [])

    def test_admission_conflict(self):
        original = self.admit()
        for body in (admission_body(visitor_id='乙'), admission_body(gate='west')):
            self.assertEqual(self.expect(409, 'POST', '/admissions', body), {
                'error': 'admission_request_conflict',
            })
        self.assertEqual(self.admit(), original)
        self.assertEqual(self.admit('next')['ticket']['entry_sequence'], 2)

    def test_departure_replay(self):
        ticket = self.admit()
        original = self.depart(ticket)
        self.assertEqual(original, {
            'request_id': 'd',
            'departure': {'session_id': 'S', 'ticket_id': 'S:1', 'exit': 'west', 'exit_sequence': 1},
        })
        self.assertEqual(self.depart(ticket), original)
        self.assertEqual(self.desk.exit_count('S'), 1)

    def test_departure_request_conflict(self):
        first = self.admit('a1')
        second = self.admit('a2')
        original = self.depart(first)
        for body in (departure_body(second), departure_body(first, gate='east')):
            rejected = self.expect(409, 'POST', '/departures', body)
            self.assertEqual(rejected, {'error': 'departure_request_conflict'})
        self.assertEqual(self.depart(first), original)
        self.assertEqual(self.depart(second, 'second')['departure']['exit_sequence'], 2)

    def test_other_request_same_ticket(self):
        ticket = self.admit()
        self.depart(ticket)
        self.assertEqual(self.expect(409, 'POST', '/departures', departure_body(ticket, 'new')), {
            'error': 'ticket_already_departed',
        })
        self.assertEqual(self.desk.exit_count('S'), 1)

    def test_recover_departure(self):
        ticket = self.admit()
        committed = self.desk.lose_reply('/departures', departure_body(ticket))
        self.assertEqual(committed['departure']['exit_sequence'], 1)
        self.desk.restart()
        self.assertEqual(self.depart(ticket), committed)
        self.expect(409, 'POST', '/departures', departure_body(ticket, 'new'))
        self.assertEqual(self.desk.exit_count('S'), 1)

    def test_departure_independent(self):
        ticket = self.admit()
        with self.desk.unavailable('entry'):
            committed = self.depart(ticket)
            self.assertEqual(committed['departure']['ticket_id'], 'S:1')
            self.assertEqual(self.depart(ticket), committed)
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/pending')['pending'], [])
        self.assertEqual(self.desk.exit_count('S'), 1)
