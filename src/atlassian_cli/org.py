#!/usr/bin/env python3
"""Atlassian organisation admin CLI: audit log events, managed users, event action types.

Uses the organisation admin API (api.atlassian.com/admin/v1/orgs/{orgId}) with an org API key,
which is separate from the site credentials the confluence and jira commands use.
"""

import argparse
import json
import sys

from atlassian_cli.config import org_setup
from atlassian_cli.http import APIError, _retry
from atlassian_cli.output import emit, emit_error, is_json_mode, set_json_mode


def _get(session, url, params=None):
    response = _retry(session.get, url, params=params)
    if response.ok:
        return response.json()
    raise APIError(response.status_code, response.text)


def fetch_events(session, base, start_ms, end_ms):
    # events-stream drops out of the window if a cursor is sent without from/to.
    window = {'from': start_ms, 'to': end_ms}
    params = dict(window)
    events = []
    while True:
        data = _get(session, f'{base}/events-stream', params)
        batch = data.get('data') or []
        events.extend(batch)
        cursor = (data.get('meta') or {}).get('next')
        if not batch or not cursor:
            return events
        params = dict(window, cursor=cursor)


def fetch_list(session, url):
    items, params = [], None
    while True:
        data = _get(session, url, params)
        items.extend(data.get('data') or [])
        nxt = (data.get('links') or {}).get('next')
        if not nxt:
            return items
        if nxt.startswith('http'):
            url, params = nxt, None
        else:
            params = {'cursor': nxt}


def _finish(args, key, items, line):
    if args.dump:
        with open(args.dump, 'w') as fh:
            json.dump({'total': len(items), key: items}, fh, indent=2)
    elif not is_json_mode():
        for item in items:
            print(line(item))
    emit('DONE', f'{len(items)} {key}', data={'total': len(items)})


def cmd_events(args):
    session, base = org_setup(args.org_id)
    events = fetch_events(session, base, args.start_ms, args.end_ms)
    _finish(args, 'events', events, lambda e: ' '.join([
        e['attributes'].get('time', ''), e['attributes'].get('action', ''),
        (e['attributes'].get('actor') or {}).get('name', '')]))


def cmd_users(args):
    session, base = org_setup(args.org_id)
    users = fetch_list(session, f'{base}/users')
    _finish(args, 'users', users,
            lambda u: f"{u.get('account_id', '')} {u.get('email', '')} {u.get('last_active', '')}")


def cmd_event_actions(args):
    session, base = org_setup(args.org_id)
    actions = fetch_list(session, f'{base}/event-actions')
    _finish(args, 'actions', actions, lambda a: a.get('id', ''))


def main():
    from atlassian_cli.update_check import check_for_update
    check_for_update()

    if '--json' in sys.argv:
        sys.argv.remove('--json')
        set_json_mode(True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--org-id', help='Organisation id (default: ATLASSIAN_ORG_ID from config)')
    common.add_argument('--dump', metavar='FILE', help='Save the full data to a JSON file')

    parser = argparse.ArgumentParser(prog='atlassian-org',
                                     description='Atlassian organisation admin: audit events, users, event actions')
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('events', parents=[common], help='Audit log events in a time window')
    p.add_argument('--from', dest='start_ms', type=int, required=True, help='Window start, epoch milliseconds')
    p.add_argument('--to', dest='end_ms', type=int, required=True, help='Window end, epoch milliseconds')
    p.set_defaults(func=cmd_events)

    p = sub.add_parser('users', parents=[common], help='Managed accounts with last-active dates')
    p.set_defaults(func=cmd_users)

    p = sub.add_parser('event-actions', parents=[common], help='Every audit event action type')
    p.set_defaults(func=cmd_event_actions)

    args = parser.parse_args()
    try:
        args.func(args)
    except APIError as e:
        emit_error(str(e))
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == '__main__':
    main()
