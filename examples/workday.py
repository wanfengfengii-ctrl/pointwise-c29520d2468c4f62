import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from session.http_service import load_ticket_key
from tests.support import Desk


def require_equal(actual, expected):
    if actual != expected:
        raise AssertionError(f'expected {expected!r}, got {actual!r}')


def report(case_id, inputs, expected, actual, downstream_expected, downstream_actual, paths, oracle):
    require_equal(actual, expected)
    require_equal(downstream_actual, downstream_expected)
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': case_id,
        'input': inputs,
        'expected': expected,
        'actual': actual,
        'downstream_expected': downstream_expected,
        'downstream_actual': downstream_actual,
        'code_paths': paths,
        'oracle': oracle,
    }, ensure_ascii=False, separators=(',', ':')), flush=True)


def run_workday(desk, script):
    def call(status, method, path, body=None):
        received, result = desk.call(method, path, body)
        require_equal(received, status)
        return result

    opened = call(200, 'POST', '/sessions', script['open'])
    require_equal(opened, {**script['open'], 'phase': 'open'})
    first, second = [call(200, 'POST', '/admissions', body) for body in script['admissions']]
    exit_second = call(200, 'POST', '/departures', {**script['departures'][0], 'proof': second['proof']})
    view = call(200, 'GET', '/sessions/show/pending')
    close_status, pending = desk.call('POST', '/sessions/show/close')
    expected_view = {
        'session_id': 'show', 'status': 'outstanding',
        'paired': [{'ticket_id': 'show:2', 'entry_sequence': 2, 'exit_sequence': 1}],
        'pending': ['show:1'],
    }
    report(
        'v3', {
            'admissions': script['admissions'],
            'first_departure': {**script['departures'][0], 'ticket_id': second['ticket']['ticket_id']},
        },
        expected_view, view, {'http': 409, 'body': expected_view}, {'http': close_status, 'body': pending},
        ['reconcile/evidence.py', 'reconcile/pairing.py', 'reconcile/pending.py', 'closing/close.py'],
        '甲先入得到第 1 单。丙后入得到第 2 单且第一个离廊，因此闭场只欠第 1 单。',
    )

    late = {**script['admissions'][0], 'request_id': 'a-late'}
    refused = call(409, 'POST', '/admissions', late)
    require_equal(refused, {'error': 'admissions_stopped'})
    require_equal(call(200, 'POST', '/admissions', script['admissions'][0]), first)
    exit_first = call(200, 'POST', '/departures', {**script['departures'][1], 'proof': first['proof']})
    summary = call(200, 'POST', '/sessions/show/close')
    call(200, 'POST', '/sessions', script['empty'])
    empty = call(200, 'POST', '/sessions/empty/close')
    desk.restart()
    historic = call(200, 'GET', '/sessions/show/summary')
    historic_empty = call(200, 'GET', '/sessions/empty/summary')

    for row, admission, departure in zip(summary['lines'], (first, second), (exit_first, exit_second)):
        require_equal(row['admission'], admission)
        require_equal(row['departure'], departure)
    require_equal(historic, summary)

    def totals(value):
        return {
            'passage_count': value['passage_count'],
            'lines': [
                [row['ticket_id'], row['visitor_id'], row['entry_sequence'], row['exit_sequence']]
                for row in value['lines']
            ],
        }

    expected_totals = {'passage_count': 2, 'lines': [['show:1', '甲', 1, 2], ['show:2', '丙', 2, 1]]}
    report(
        'v7', {'last_departure': script['departures'][1], 'delayed_new_request': late},
        expected_totals, totals(summary), expected_totals, totals(historic),
        ['admission/issue.py', 'closing/eligibility.py', 'closing/summary.py', 'closing/filing.py'],
        '新请求已被拒。按首次入廊顺序列甲、丙，实际离廊序次分别为 2、1。',
    )
    expected_empty = {'session_id': 'empty', 'passage_count': 0, 'lines': []}
    report(
        'v8', script['empty'], expected_empty, empty, expected_empty, historic_empty,
        ['closing/close.py', 'closing/summary.py', 'closing/filing.py', 'session/storage.py'],
        '空场没有任何实发，明细为空且计数为零。',
    )


def main():
    parser = argparse.ArgumentParser(description='演示通廊固定方向值班流程')
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--requests', required=True, type=Path)
    args = parser.parse_args()
    key = load_ticket_key(args.config)
    script = json.loads(args.requests.read_text(encoding='utf-8'))
    with TemporaryDirectory() as directory:
        with Desk(Path(directory), key) as desk:
            run_workday(desk, script)


if __name__ == '__main__':
    main()
