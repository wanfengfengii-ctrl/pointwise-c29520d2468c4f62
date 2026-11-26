from tests.support import DeskTestCase, admission_body, departure_body, session_body


class OpeningTests(DeskTestCase):
    def test_open(self):
        self.assertEqual(self.open(), {
            'session_id': 'S', 'gates': ['east', 'west'],
            'direction': {'entrance': 'east', 'exit': 'west'}, 'phase': 'open',
        })
        other = self.expect(200, 'POST', '/sessions', session_body('T', entrance='west', exit_gate='east'))
        self.assertEqual(other['direction'], {'entrance': 'west', 'exit': 'east'})
        ticket = self.expect(200, 'POST', '/admissions', admission_body(session_id='T', gate='west'))
        result = self.expect(200, 'POST', '/departures', departure_body(ticket, session_id='T', gate='east'))
        self.assertEqual(result['departure'], {
            'session_id': 'T', 'ticket_id': 'T:1', 'exit': 'east', 'exit_sequence': 1,
        })

    def test_invalid_configuration(self):
        invalid = (
            {**session_body(), 'gates': ['east', 'east']},
            {**session_body(), 'gates': ['east']},
            session_body(entrance='north'),
            session_body(exit_gate='east'),
            {**session_body(), 'direction': ['east', 'west']},
            {**session_body(), 'direction': {'entrance': 'east', 'exit': ['west']}},
            {**session_body(), 'session_id': 'S/next'},
        )
        for body in invalid:
            with self.subTest(body=body):
                self.expect(400, 'POST', '/sessions', body)
        self.expect(404, 'GET', '/sessions/S/pending')
        self.open()

    def test_session_conflict(self):
        self.open()
        self.expect(409, 'POST', '/sessions', session_body())
        self.expect(409, 'POST', '/sessions', session_body(entrance='west', exit_gate='east'))
        self.expect(409, 'POST', '/admissions', admission_body('wrong', gate='west'))
        receipt = self.admit('right')
        self.assertEqual(receipt['ticket']['entrance'], 'east')
        self.assertEqual(receipt['ticket']['exit'], 'west')
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/pending')['pending'], ['S:1'])

    def test_wrong_entrance(self):
        self.open()
        rejected = self.expect(409, 'POST', '/admissions', admission_body(gate='west'))
        self.assertEqual(rejected, {'error': 'wrong_entrance'})
        self.assertEqual(self.expect(200, 'GET', '/sessions/S/pending'), {
            'session_id': 'S', 'status': 'ready', 'paired': [], 'pending': [],
        })
        self.assertEqual(self.admit()['ticket']['entry_sequence'], 1)
