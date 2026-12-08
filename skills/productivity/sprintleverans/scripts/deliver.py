#!/usr/bin/env python3
"""Check, prepare and deliver a sprintleverans pack through the installed Tengella CLI.

  check      lint every selected order.json against FIELDS.md; no network
  preflight  resolve environment, UTV type, requester, sprint and duplicates into readiness.json
  run        take each selected item to its stage; --dry-run prints the plan without writing
  verify     read back Orders and linked stories; write remote-verification.json and LEVERANS-<N>.md
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

NARRATIVE = ['purpose', 'customerNeed', 'howIsItSolvedToday', 'whereInSystem', 'whereToSolve',
             'suggestedSolution', 'solution', 'implementationDetails']
# The API accepts Lösning and Implementationsdetaljer once the Order is in sprint.
LATE_FIELDS = {'solution', 'implementationDetails'}
ORDER_FIELDS = {'title', 'note', 'contacts', *NARRATIVE}
STATUS = {'created': 1, 'submitted': 2, 'approved': 5, 'in-sprint': 10, 'developed': 7}
STEPS = [('submit', 2, 'submitted'), ('approve', 5, 'approved'), ('prioritize', 5, 'approved'),
         ('assign-sprint', 10, 'in-sprint')]
STAGE_ORDER = ['created', 'submitted', 'approved', 'in-sprint', 'developed']
COMPLEXITY_LEVELS = ('Låg', 'Medel', 'Hög', 'Extrem')
ASSIGNMENTS_PR = 'Tengella_bare PR 6095 and the matching CLI change'
URL = re.compile(r'https?://\S+')
UUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.IGNORECASE)
ISSUE_KEY = re.compile(r'^[A-Z]+-\d+$')
COMMIT = re.compile(r'^[0-9a-f]{40}$', re.IGNORECASE)
LINK_SCOPE = 'tengella:operations:developmentlink:write'


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path: Path):
    return json.loads(path.read_text())


def save(path: Path, value) -> None:
    temp = path.with_suffix('.new')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    temp.replace(path)


class Pack:
    def __init__(self, root: Path):
        self.root = root
        self.manifest = load(root / 'manifest.json')

    def items(self, selected_only=True):
        for item in self.manifest['items']:
            if item.get('group') == 'done' and (item.get('selected') or not selected_only):
                yield item, load(self.root / item['directory'] / 'order.json')


# ---------------------------------------------------------------- check

def lint(order: dict, root: Path) -> list[str]:
    """Mechanical FIELDS.md rules; judgement (voice, outcome-first) stays with the reviewer."""
    problems = []
    unknown = set(order) - ORDER_FIELDS - {'images', 'complexity', 'developmentLinks'}
    if unknown:
        problems.append(f'unknown fields: {sorted(unknown)}')
    if 'developmentLinks' in order:
        problems += lint_links(order['developmentLinks'])
        linked = linked_sources(order['developmentLinks'])
        for line in (order.get('implementationDetails') or '').splitlines():
            if any(source in line for source in linked):
                problems.append(f'source already under Utvecklingsarbete; drop it from Källor: {line.strip()[:60]}')
    if 'complexity' in order:
        rating = order['complexity'] if isinstance(order['complexity'], dict) else {}
        if rating.get('level') not in COMPLEXITY_LEVELS:
            problems.append(f"complexity.level must be one of {list(COMPLEXITY_LEVELS)}")
        if type(rating.get('points')) is not int or rating['points'] < 1:
            problems.append('complexity.points must be a positive integer')
        if not str(rating.get('reason') or '').strip():
            problems.append('complexity.reason is empty; state the evidence behind the rating')
    for field in ('title', 'purpose', 'customerNeed', 'howIsItSolvedToday', 'solution',
                  'implementationDetails', 'note'):
        if not str(order.get(field) or '').strip():
            problems.append(f'{field} is empty')
    if len(order.get('title') or '') > 70:
        problems.append('title is longer than 70 characters')
    solution = order.get('solution') or ''
    if len(solution.split()) > 60:
        problems.append(f'solution has {len(solution.split())} words; the slide allows 60')
    if URL.search(solution) or re.search(r'\bPR\s*\d+', solution):
        problems.append('solution contains a URL or PR reference; move it to implementationDetails')
    note = order.get('note') or ''
    if '\n' in note.strip() or not note.startswith('Sprint '):
        problems.append('note must be one line starting "Sprint <N>, arbete …"')
    # The Operations API HTML-encodes the note and WebGUI shows it raw, so U+00A0–U+00FF
    # (·, å, ä, ö) appear as entities in Kommentar until the API stores it as plain text.
    if encoded := sorted({c for c in note if '\u00a0' <= c <= '\u00ff'}):
        problems.append(f"note contains {''.join(encoded)}, which Kommentar shows as HTML entities")
    for line in (order.get('implementationDetails') or '').splitlines():
        if URL.search(line) and not re.match(r'^\s*(?:[-+*]|•)\s+', line):
            problems.append(f'source URL outside a bullet: {line.strip()[:60]}')
    sentences = {}
    for field in NARRATIVE:
        for sentence in re.split(r'(?<=[.!?])\s+|\n+', order.get(field) or ''):
            key = sentence.strip(' •').lower()
            if len(key) > 40:
                if key in sentences and sentences[key] != field:
                    problems.append(f'{field} repeats a sentence from {sentences[key]}')
                sentences.setdefault(key, field)
    for image in order.get('images', []):
        path = root / image['path']
        if image.get('field') not in NARRATIVE:
            problems.append(f"{image['path']}: field must be one of {NARRATIVE}")
        if path.suffix.lower() not in ('.png', '.jpg', '.jpeg') or not path.is_file():
            problems.append(f"{image['path']}: missing or not PNG/JPEG")
        if not image.get('alt') or len(image['alt']) > 500:
            problems.append(f"{image['path']}: alt text missing or over 500 characters")
        size = image_size(path) if path.is_file() else None
        # Present draws images about 1200 CSS px wide. 1280 px matches verify-webgui stills
        # while rejecting small thumbnails and tall full-page captures; 1600+ px / 2x stays preferred.
        if size and (size[0] < MIN_IMAGE_WIDTH or size[1] > 1.25 * size[0]):
            problems.append(f"{image['path']}: {size[0]}x{size[1]}; capture a crop at least "
                            f"{MIN_IMAGE_WIDTH} px wide and at most 1.25x as tall as wide")
    return problems


MIN_IMAGE_WIDTH = 1280


def lint_links(links) -> list[str]:
    """Shape of the Utvecklingsarbete links: Linear issues, delivery PRs and existing origins."""
    if not isinstance(links, dict) or set(links) - {'issues', 'pullRequests', 'origins'}:
        return ['developmentLinks takes only issues, pullRequests and origins']
    problems, keys = [], set()
    for issue in links.get('issues', []):
        key = issue.get('key')
        if not ISSUE_KEY.match(str(key)) or not UUID.match(str(issue.get('id'))):
            problems.append(f'developmentLinks issue {key}: needs key and the Linear issue UUID as id')
        if not title_ok(issue.get('title')):
            problems.append(f'developmentLinks issue {key}: needs its Linear title (at most 300 characters)')
        if key in keys:
            problems.append(f'developmentLinks issue {key} is listed twice')
        keys.add(key)
    for pr in links.get('pullRequests', []):
        label = f"developmentLinks PR {pr.get('id')}"
        if (type(pr.get('id')) is not int or pr['id'] < 1 or not UUID.match(str(pr.get('repositoryId')))
                or not pr.get('project') or not pr.get('repository')):
            problems.append(f'{label}: needs id, repositoryId, project and repository')
        if not title_ok(pr.get('title')):
            problems.append(f'{label}: needs its PR title (at most 300 characters)')
        if pr.get('issue') is not None and pr['issue'] not in keys:
            problems.append(f"{label}: issue {pr['issue']} is not in developmentLinks.issues")
        if (merge := pr.get('merge')) is not None:
            if not isinstance(merge, dict) or not COMMIT.match(str(merge.get('commit'))) or not offset_time(merge.get('mergedAt')):
                problems.append(f'{label}: merge needs a 40-character commit and mergedAt with an offset')
    for origin in links.get('origins', []):
        issues = origin.get('issues') or []
        if (origin.get('kind') not in ('ticket', 'order') or not str(origin.get('number') or '').isdigit()
                or not issues or set(issues) - keys):
            problems.append(f"developmentLinks origin {origin.get('kind')} {origin.get('number')}: needs kind ticket "
                            'or order, its business number and issues from developmentLinks.issues')
    return problems


def support_ticket(order: dict) -> str | None:
    """Supportärende: the customer Ticket the Order answers, when exactly one Ticket is its origin."""
    tickets = {str(o['number']) for o in (order.get('developmentLinks') or {}).get('origins', [])
               if o.get('kind') == 'ticket'}
    return tickets.pop() if len(tickets) == 1 else None


def title_ok(title) -> bool:
    """Utvecklingsarbete shows the title beside the issue key or PR number."""
    return isinstance(title, str) and 0 < len(title.strip()) <= 300


def linked_sources(links) -> list[str]:
    """URL tails of the issues and PRs that Utvecklingsarbete shows, to find them again in Källor."""
    if not isinstance(links, dict):
        return []
    return ([f"linear.app/tengella/issue/{issue.get('key')})" for issue in links.get('issues', [])] +
            [f"/_git/{pr.get('repository')}/pullrequest/{pr.get('id')})" for pr in links.get('pullRequests', [])])


def offset_time(value) -> bool:
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).tzinfo is not None
    except ValueError:
        return False


def link_targets(order: dict, state: dict):
    """The delivered Order gets every link; an existing origin gets its own issues and their PRs."""
    links = order.get('developmentLinks') or {}
    issues, prs = links.get('issues', []), links.get('pullRequests', [])
    if state.get('id') is not None and (issues or prs):
        yield f"order-{state['number']}", 'order', ['--id', str(state['id'])], issues, prs
    for origin in links.get('origins', []):
        keys = set(origin['issues'])
        yield (f"{origin['kind']}-{origin['number']}", origin['kind'], [str(origin['number'])],
               [i for i in issues if i['key'] in keys], [p for p in prs if p.get('issue') in keys])


def link_gaps(actual: list | None, issues: list, prs: list) -> tuple[list[str], dict, list]:
    """Compare direct links read back from `show` with the expected ones.
    Returns gaps, the direct PR link per PR ID, and the PRs whose merge is still to record."""
    direct = [link for link in actual or [] if link.get('direct')]
    gaps, found, unmerged = [], {}, []
    for issue in issues:
        if not any(link.get('kind') == 'linearIssue'
                   and str((link.get('linearIssue') or {}).get('issueId', '')).lower() == issue['id'].lower()
                   for link in direct):
            gaps.append(f"{issue['key']} is not linked")
        elif not any(link.get('kind') == 'linearIssue' and link.get('title') == issue['title']
                     and str((link.get('linearIssue') or {}).get('issueId', '')).lower() == issue['id'].lower()
                     for link in direct):
            gaps.append(f"{issue['key']} title is not set")
    for pr in prs:
        link = next((link for link in direct if link.get('kind') == 'pullRequest'
                     and (link.get('pullRequest') or {}).get('pullRequestId') == pr['id']
                     and str(link['pullRequest'].get('repositoryId', '')).lower() == pr['repositoryId'].lower()), None)
        if not link:
            gaps.append(f"PR {pr['id']} is not linked")
            continue
        delivers = (link.get('issue') or {}).get('identifier')
        if pr.get('issue') and delivers != pr['issue']:
            # A PR has one delivering issue shared by every origin; a different one is a conflict.
            gaps.append(f"PR {pr['id']} delivers {delivers}, expected {pr['issue']}; resolve it by hand")
            continue
        found[pr['id']] = link
        if link.get('title') != pr['title']:
            gaps.append(f"PR {pr['id']} title is not set")
        if pr.get('merge'):
            recorded = (link.get('merge') or {}).get('commitId')
            if not recorded:
                unmerged.append(pr)
            elif recorded.lower() != pr['merge']['commit'].lower():
                gaps.append(f"PR {pr['id']} has merge {recorded[:10]} recorded, expected {pr['merge']['commit'][:10]}")
    return gaps, found, unmerged


def image_size(path: Path) -> tuple[int, int] | None:
    """Width and height from a PNG or baseline/progressive JPEG header."""
    data = path.read_bytes()
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return int.from_bytes(data[16:20], 'big'), int.from_bytes(data[20:24], 'big')
    position = 2
    while data[:2] == b'\xff\xd8' and position + 9 < len(data):
        marker, length = data[position + 1], int.from_bytes(data[position + 2:position + 4], 'big')
        if marker in (0xC0, 0xC1, 0xC2):
            return (int.from_bytes(data[position + 7:position + 9], 'big'),
                    int.from_bytes(data[position + 5:position + 7], 'big'))
        position += 2 + length
    return None


def check(pack: Pack) -> int:
    failures = 0
    for item, order in pack.items(selected_only=False):
        problems = lint(order, pack.root)
        failures += bool(problems)
        print(json.dumps({'item': item['id'], 'ok': not problems, 'problems': problems}, ensure_ascii=False))
    return 1 if failures else 0


# ---------------------------------------------------------------- CLI plumbing

class Cli:
    def __init__(self, pack: Pack, readiness: dict | None, dry_run=False):
        self.pack, self.readiness, self.dry_run = pack, readiness or {}, dry_run
        env = pack.manifest['environment']
        self.target = ['--environment', env] + (['--apphost', self.readiness['apphost']] if self.readiness.get('apphost') else [])
        self.confirm = ['--confirm', 'production'] if env == 'production' else ['--yes']

    def read(self, *args: str) -> dict:
        result = subprocess.run(['tengella', *args, *self.target, '--json'], capture_output=True, text=True)
        document = json.loads(result.stdout)
        if result.returncode or not document.get('success'):
            raise RuntimeError(f"tengella {' '.join(args)}: {document.get('errors')}")
        return document['data']

    def write(self, args: list[str], output: Path) -> tuple[int, dict]:
        command = ['tengella', *args, *self.target, '--expected-environment', self.readiness['fingerprint'],
                   *self.confirm, '--json']
        if self.dry_run:
            print('DRY', shlex.join(command))
            return 0, {}
        with (self.pack.root / 'commands.txt').open('a') as log:
            log.write(shlex.join(command) + '\n')
        result = subprocess.run(command, capture_output=True, text=True)
        try:
            document = json.loads(result.stdout)
        except json.JSONDecodeError:
            document = {'success': False, 'errors': [{'code': 'unparsed', 'message': 'Inspect commands.txt and the CLI log.'}]}
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(document, ensure_ascii=False, indent=2) + '\n')
        return result.returncode, document


# ---------------------------------------------------------------- preflight

def preflight(pack: Pack, apphost: str | None) -> int:
    verify_readiness()
    manifest = pack.manifest
    cli = Cli(pack, {'apphost': apphost})
    status = subprocess.run(['tengella', 'account', 'status', '--json'], capture_output=True, text=True)
    active = json.loads(status.stdout)['data']['activeEnvironment']
    if active['name'] != manifest['environment']:
        # `account status --environment` still reports the active environment; login switches it
        # without a browser when the target session is ready.
        raise SystemExit(f"Active CLI environment is {active['name']}, manifest wants {manifest['environment']}; "
                         f"select it with `tengella account login --provider tengella --environment {manifest['environment']}"
                         f"{' --apphost ' + apphost if apphost else ''} --json`.")
    if apphost and Path(active.get('appHost') or '').resolve() != Path(apphost).resolve():
        raise SystemExit(f"Active AppHost is {active.get('appHost')}; select it with "
                         f"`tengella account login --provider tengella --environment {manifest['environment']} --apphost {apphost} --json`.")
    if 'tengella:operations:order:write' not in (active.get('sessionKey') or ''):
        raise SystemExit('The CLI session lacks Order write scope; sign in again with consent.')
    types = cli.read('order', 'options', '--kind', 'types', '--page-size', '100')['items']
    # The Operations contract names the Order's requester its handler.
    requesters = cli.read('order', 'options', '--kind', 'handlers', '--page-size', '100')['items']
    utv = [t for t in types if t['label'] == 'UTV']
    requester = [r for r in requesters if r['label'] == manifest['requester']]
    # Ansvarig på utv. defaults to the requester: internal work is delivered by the one who orders it.
    developer = [r for r in requesters if r['label'] == manifest.get('developer', manifest['requester'])]
    sprint = cli.read('order', 'sprint', 'show', '--sprint', str(manifest['sprint']))
    if len(utv) != 1 or len(requester) != 1 or len(developer) != 1 or not sprint.get('exists'):
        raise SystemExit(json.dumps({'utv': utv, 'requester': requester, 'developer': developer, 'sprint': sprint},
                                    ensure_ascii=False))
    # The complexities option kind ships with the developer and complexity write fields, so it
    # tells whether this server and CLI accept them.
    try:
        levels = cli.read('order', 'options', '--kind', 'complexities', '--page-size', '100')['items']
        assignments = {'developerId': developer[0]['id'], 'complexities': {l['label']: l['id'] for l in levels}}
    except RuntimeError as error:
        assignments = None
        print(json.dumps({'warning': f'Ansvarig and Komplexitet are not writable yet ({ASSIGNMENTS_PR}): {error}'},
                         ensure_ascii=False))
    link_writes = LINK_SCOPE in (active.get('sessionKey') or '')
    origins, missing = {(o['kind'], str(o['number'])) for _, order in pack.items()
                        for o in (order.get('developmentLinks') or {}).get('origins', [])}, []
    if any(order.get('developmentLinks') for _, order in pack.items()) and not link_writes:
        print(json.dumps({'warning': 'The CLI session lacks the development link write scope; run will report '
                                     'every link as a gap. Sign in again with consent to add them.'}), flush=True)
    tickets = {}
    for kind, number in sorted(origins):
        try:
            shown = cli.read(kind, 'show', number)
            if kind == 'ticket':
                tickets[number] = shown['ticket']['id']
        except RuntimeError as error:
            missing.append(f'{kind} {number}: {error}')
    if missing:
        raise SystemExit(json.dumps({'unreadableOrigins': missing}, ensure_ascii=False))
    titles = {order['title'].strip().lower(): item for item, order in pack.items(selected_only=False)}
    # An Order an earlier run delivered for the same item is that item, not a duplicate.
    ledger_path = pack.root / 'ledger.json'
    delivered = {key: state.get('id') for key, state in
                 (load(ledger_path)['orders'] if ledger_path.exists() else {}).items()}
    duplicates, cursor, checked = [], None, 0
    while True:
        # `order list` defaults to active Orders; duplicates include closed ones.
        page = cli.read('order', 'list', '--status', 'any', '--page-size', '100',
                        *(['--after', cursor] if cursor else []))
        for order in page['items']:
            checked += 1
            item = titles.get(order['title'].strip().lower())
            # An item already bound to this Order through existingOrderId is not a duplicate.
            if item and order['id'] not in (item.get('existingOrderId'), delivered.get(item['id'])):
                duplicates.append({'item': item['id'], 'orderId': order['id'],
                                   'number': order['number'], 'status': order['statusName']})
        cursor = page.get('nextCursor')
        if not page.get('hasNextPage') or not cursor:
            break
    readiness = {'checkedAt': now(), 'environment': active['name'], 'api': active['api'].rstrip('/') + '/',
                 'fingerprint': active['fingerprint'], 'apphost': apphost, 'utvTypeId': utv[0]['id'],
                 'handlerId': requester[0]['id'], 'assignments': assignments, 'sprint': sprint,
                 'linkWrites': link_writes, 'tickets': tickets,
                 'duplicates': {'checked': checked, 'matches': duplicates}}
    save(pack.root / 'readiness.json', readiness)
    print(json.dumps({k: readiness[k] for k in ('environment', 'utvTypeId', 'handlerId', 'assignments', 'linkWrites')} |
                     {'sprint': sprint['iterationPath'], 'duplicates': duplicates}, ensure_ascii=False))
    return 1 if duplicates else 0


# ---------------------------------------------------------------- run

def run(pack: Pack, dry_run: bool) -> int:
    # Fail before the ledger, delivery lock, or any remote operation is started.
    verify_readiness()
    manifest, root = pack.manifest, pack.root
    readiness = load(root / 'readiness.json')
    if not dry_run and not manifest['authorization'].get('orderWrites'):
        raise SystemExit('manifest.authorization.orderWrites is false; record the user\'s instruction first.')
    if readiness['duplicates']['matches']:
        raise SystemExit('readiness.json lists duplicate titles; set existingOrderId or retitle, then rerun preflight.')
    choices = manifest['choices']
    if set(choices) != {'requireCustomerAccept', 'shouldBeInvoiced'} or None in choices.values():
        raise SystemExit('manifest.choices needs explicit requireCustomerAccept and shouldBeInvoiced.')
    cli = Cli(pack, readiness, dry_run)
    ledger_path = root / 'ledger.json'
    ledger = load(ledger_path) if ledger_path.exists() else {'operations': [], 'orders': {}}
    lock = root / '.delivery.lock'
    if not dry_run:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.write(descriptor, str(os.getpid()).encode())
        os.close(descriptor)

    def persist():
        if not dry_run:
            save(ledger_path, ledger)

    def dispatch(item, step, args):
        """Record the operation ID before sending; refuse to resend an uncertain one."""
        key = f"{item['id']}/{step}"
        previous = next((row for row in ledger['operations'] if row['key'] == key), None)
        if previous and previous['state'] == 'verified':
            return load(root / previous['response'])['data']
        if previous:
            raise RuntimeError(f"{key}: operation {previous['operationId']} needs `tengella order operation` "
                               'inspection; deliver.py never resends it with a new ID.')
        operation = str(uuid.uuid4())
        output = root / item['directory'] / 'execution' / f'{step}.json'
        row = {'key': key, 'operationId': operation, 'state': 'dispatching', 'startedAt': now(),
               'response': str(output.relative_to(root))}
        if not dry_run:
            ledger['operations'].append(row)
        persist()
        code, document = cli.write([*args, '--operation-id', operation], output)
        if dry_run:
            return {'orderId': 0, 'number': '0', 'revision': 'REV', 'status': None, 'syncState': 'NotRequired',
                    'operation': {'revision': 'REV', 'state': 'Associated', 'file': {'sha256': ''}}}
        row.update({'exitCode': code, 'finishedAt': now(), 'errors': document.get('errors', []),
                    'state': 'verified' if code == 0 else 'needs-inspection'})
        persist()
        if code:
            raise RuntimeError(f'{key}: exit {code}; operation {operation} retained for inspection.')
        return document['data']

    def applied(item, step):
        """For an existing Order, a step an earlier run verified is skipped: its cached revision
        predates later steps and manual edits, so the live revision from `order show` stands."""
        return bool(item.get('existingOrderId')) and any(
            row['key'] == f"{item['id']}/{step}" and row['state'] == 'verified' for row in ledger['operations'])

    def wanted(order):
        """Supportärende, Ansvarig på utv. and the agent's confirmed complexity rating."""
        values = {}
        if (ticket := readiness.get('tickets', {}).get(support_ticket(order) or '')) is not None:
            values['ticketId'] = ticket
        if support := readiness.get('assignments'):
            values['developerId'] = support['developerId']
            if rating := order.get('complexity'):
                values |= {'complexityId': support['complexities'][rating['level']],
                           'complexityPoints': rating['points']}
        return values

    def assign(item, order, identifier, revision, live, status, fresh):
        """Write the fields that differ from `live`. With a fresh read, a step an earlier run verified
        is skipped: its value was changed by hand since, and the live revision stands."""
        current = {**live, 'ticketId': (live.get('ticket') or {}).get('id')}
        change = {k: v for k, v in wanted(order).items() if current.get(k) != v}
        if current['ticketId'] is not None:
            change.pop('ticketId', None)  # Supportärende set by hand stands; verify reports a mismatch.
        if not change:
            return revision
        step = f"assign-{hashlib.sha256(json.dumps(change, sort_keys=True).encode()).hexdigest()[:8]}"
        if fresh and any(row['key'] == f"{item['id']}/{step}" and row['state'] == 'verified'
                         for row in ledger['operations']):
            return revision
        file = root / item['directory'] / 'execution' / f'{step}-request.json'
        if dry_run:
            print('DRY fields', json.dumps(change, ensure_ascii=False))
        else:
            file.parent.mkdir(exist_ok=True)
            save(file, change)
        return effects(dispatch(item, step, ['order', 'update', '--id', str(identifier), '--expected-revision', revision,
                                             '--fields-file', str(file)]), status)['revision']

    def link(item, order, state):
        """Ensure the Utvecklingsarbete links on the Order and its origins. The writes are idempotent and
        carry no operation ID, so the target's `show` readback, not the exit code, decides the outcome."""
        record = ledger.setdefault('links', {}).setdefault(item['id'], {})
        for key, kind, ref, issues, prs in link_targets(order, state):
            # A verified target is skipped only while the links it expects are unchanged.
            want = hashlib.sha256(json.dumps([issues, prs], sort_keys=True).encode()).hexdigest()[:12]
            if record.get(key, {}).get('state') == 'verified' and record[key].get('want') == want:
                continue
            denied = ('manifest.authorization.developmentLinks is not granted'
                      if not manifest['authorization'].get('developmentLinks') else
                      'the CLI session lacks the development link write scope; rerun preflight after signing in'
                      if not readiness.get('linkWrites') else None)
            if denied and not dry_run:
                record[key] = {'state': 'gap', 'gaps': [denied]}
                continue
            folder, errors = root / item['directory'] / 'execution', []

            def write(name, args):
                code, document = cli.write([kind, 'development-link', *args], folder / f'link-{key}-{name}.json')
                if code or (not dry_run and not (document.get('data') or {}).get('readbackVerified')):
                    errors.append(f"{name}: exit {code} {document.get('errors') or ''}".strip())

            keys = {issue['key']: issue['id'] for issue in issues}
            for issue in issues:
                write(issue['key'], ['ensure', *ref, '--linear-issue', issue['key'], '--linear-issue-id', issue['id'],
                                     '--title', issue['title']])
            for pr in prs:
                write(f"pr-{pr['id']}", ['ensure', *ref, '--pull-request', str(pr['id']),
                                         '--repository-id', pr['repositoryId'], '--project', pr['project'],
                                         '--repository', pr['repository'], '--title', pr['title'],
                                         *(['--linear-issue', pr['issue'], '--linear-issue-id', keys[pr['issue']]]
                                           if pr.get('issue') else [])])
            if dry_run:
                for pr in prs:
                    if pr.get('merge'):
                        write(f"merge-{pr['id']}", ['record-merge', *ref, '--link-id', 'LINK',
                                                    '--commit', pr['merge']['commit'], '--merged-at', pr['merge']['mergedAt']])
                continue
            gaps, found, unmerged = link_gaps(cli.read(kind, 'show', *ref).get('developmentLinks'), issues, prs)
            for pr in unmerged:
                write(f"merge-{pr['id']}", ['record-merge', *ref, '--link-id', str(found[pr['id']]['id']),
                                            '--commit', pr['merge']['commit'], '--merged-at', pr['merge']['mergedAt']])
            if unmerged:
                gaps, _, unmerged = link_gaps(cli.read(kind, 'show', *ref).get('developmentLinks'), issues, prs)
                gaps += [f"PR {pr['id']} merge is not recorded" for pr in unmerged]
            record[key] = ({'state': 'verified', 'checkedAt': now(), 'want': want} if not gaps else
                           {'state': 'gap', 'checkedAt': now(), 'gaps': gaps, 'errors': errors})

    def refresh(item, order, state):
        """Push narrative edits made in order.json after delivery. The ledger keeps what each field holds;
        an Order delivered before that record falls back to the requests the earlier run sent."""
        late = STAGE_ORDER.index(item.get('stage', 'developed')) >= STAGE_ORDER.index('in-sprint')
        content = {k: v for k, v in order.items() if k in ORDER_FIELDS and (late or k not in LATE_FIELDS)}
        sent = state.get('content')
        if sent is None:
            sent = {}
            for name in ('create-request', 'update-early-request', 'update-late-request'):
                path = root / item['directory'] / 'execution' / f'{name}.json'
                if path.exists():
                    sent |= load(path).get('content', {})
        change = {k: v for k, v in content.items() if sent.get(k) != v}
        if change:
            live = cli.read('order', 'show', '--id', str(state['id']))
            step = f"content-{hashlib.sha256(json.dumps(change, sort_keys=True).encode()).hexdigest()[:8]}"
            file = root / item['directory'] / 'execution' / f'{step}-request.json'
            if not dry_run:
                save(file, {'content': change})
            state['revision'] = effects(dispatch(item, step, ['order', 'update', '--format', 'markdown',
                                                              '--id', str(state['id']), '--expected-revision',
                                                              live['revision'], '--fields-file', str(file)]),
                                        live['statusId'])['revision']
        state['content'] = sent | change

    def link_safely(item, order, state):
        """Link gaps never block the Order: report them and let a rerun or the user resolve them."""
        try:
            link(item, order, state)
        except Exception as error:
            ledger.setdefault('links', {}).setdefault(item['id'], {})['read'] = {'state': 'gap', 'gaps': [str(error)]}
        persist()

    def effects(data, status):
        if dry_run:
            return {'revision': 'REV', 'workItemId': None, 'syncState': 'NotRequired', 'orderId': 0, 'number': '0'}
        value = data['effects']
        assert data['localState'] == 'confirmed' and data['readbackVerified'] is True, data
        assert value['statusId'] == status, value
        assert value['syncState'] in ('NotRequired', 'Succeeded'), value
        return value

    try:
        for item, order in pack.items():
            state = ledger['orders'].setdefault(item['id'], {'title': order['title']})
            if state.get('state') == item.get('stage', 'developed'):
                # Delivered earlier: push narrative edits and backfill Ansvarig and Komplexitet only.
                if state.get('id'):
                    try:
                        refresh(item, order, state)
                        if wanted(order):
                            live = cli.read('order', 'show', '--id', str(state['id']))
                            state['revision'] = assign(item, order, state['id'], live['revision'], live,
                                                       live['statusId'], True)
                        state.pop('blocker', None)
                    except Exception as error:
                        state['blocker'] = str(error)
                        print(json.dumps({'event': 'blocked', 'item': item['id'], 'reason': str(error)},
                                         ensure_ascii=False), flush=True)
                    persist()
                link_safely(item, order, state)
                continue
            state.pop('blocker', None)
            folder = root / item['directory']
            target = STAGE_ORDER.index(item.get('stage', 'developed'))
            content = {k: v for k, v in order.items() if k in ORDER_FIELDS}
            try:
                if item.get('existingOrderId'):
                    current = cli.read('order', 'show', '--id', str(item['existingOrderId']))
                    identifier, number, revision = current['id'], current['number'], current['revision']
                    reached = next((s for s, n in STATUS.items() if n == current['statusId']), 'created')
                    done = STAGE_ORDER.index(reached)
                    # Approved and prioritized share a status; the queue position tells them apart.
                    prioritized = reached != 'approved' or current.get('priority') is not None
                    early = {k: v for k, v in content.items() if k not in LATE_FIELDS}
                    file = folder / 'execution' / 'update-early-request.json'
                    if not dry_run:
                        save(file, {'content': early})
                    if not applied(item, 'update-early'):
                        revision = effects(dispatch(item, 'update-early', ['order', 'update', '--format', 'markdown', '--id', str(identifier),
                                           '--expected-revision', revision, '--fields-file', str(file)]), current['statusId'])['revision']
                    current_status = current['statusId']
                    revision = assign(item, order, identifier, revision, current, current_status, True)
                else:
                    creation = {'orderTypeId': readiness['utvTypeId'], 'handlerId': readiness['handlerId'], **choices,
                                'content': {k: v for k, v in content.items() if k not in LATE_FIELDS}}
                    file = folder / 'execution' / 'create-request.json'
                    if not dry_run:
                        file.parent.mkdir(exist_ok=True)
                        save(file, creation)
                    result = effects(dispatch(item, 'create', ['order', 'create', '--format', 'markdown', '--fields-file', str(file)]), 1)
                    identifier, number, revision, done = result['orderId'], result['number'], result['revision'], 0
                    prioritized, current_status = False, 1
                    revision = assign(item, order, identifier, revision, {}, current_status, False)
                state.update({'id': identifier, 'number': number, 'state': STAGE_ORDER[done],
                              'url': f"{readiness['api']}Order/Review?orderId={identifier}"})
                persist()
                for verb, status, stage in STEPS:
                    position = STAGE_ORDER.index(stage)
                    if position > target:
                        break
                    if position < done or (position == done and (verb != 'prioritize' or prioritized)):
                        continue
                    args = ['order', verb, '--id', str(identifier), '--expected-revision', revision]
                    if verb == 'assign-sprint':
                        args += ['--sprint', str(manifest['sprint'])]
                    result = effects(dispatch(item, verb, args), status)
                    current_status = status
                    revision = result['revision']
                    state.update({'state': stage, 'revision': revision, 'workItemId': result.get('workItemId'),
                                  'syncState': result['syncState']})
                    persist()
                if target >= STAGE_ORDER.index('in-sprint'):
                    late = {k: v for k, v in content.items() if k in LATE_FIELDS}
                    file = folder / 'execution' / 'update-late-request.json'
                    if not dry_run:
                        save(file, {'content': late})
                    if not applied(item, 'update-late'):
                        revision = effects(dispatch(item, 'update-late', ['order', 'update', '--format', 'markdown', '--id', str(identifier),
                                           '--expected-revision', revision, '--fields-file', str(file)]), current_status)['revision']
                    for index, image in enumerate(order.get('images', [])):
                        if applied(item, f'image-{index}'):
                            continue
                        source = root / image['path']
                        digest = hashlib.sha256(source.read_bytes()).hexdigest().upper()
                        data = dispatch(item, f'image-{index}', ['order', 'file', 'upload', '--id', str(identifier),
                                        '--expected-revision', revision, '--content-file', str(source),
                                        '--field', image['field'], '--alt', image['alt']])
                        if not dry_run:
                            assert data['readbackVerified'] is True and data['operation']['state'] == 'Associated', data
                            assert data['operation']['file']['sha256'].upper() == digest, 'uploaded bytes differ'
                        revision = data['operation']['revision']
                if target == STAGE_ORDER.index('developed') and current_status != STATUS['developed']:
                    result = effects(dispatch(item, 'mark-developed', ['order', 'mark-developed', '--id', str(identifier),
                                     '--expected-revision', revision]), 7)
                    revision = result['revision']
                    state.update({'state': 'developed', 'revision': revision, 'workItemId': result.get('workItemId'),
                                  'syncState': result['syncState'],
                                  'presentationUrl': f"{readiness['api']}Order/Present?orderId={identifier}"})
                # What the Order now holds, so a later edit to order.json is pushed by `refresh`.
                state['content'] = {k: v for k, v in content.items()
                                    if target >= STAGE_ORDER.index('in-sprint') or k not in LATE_FIELDS}
                persist()
                link_safely(item, order, state)
                print(json.dumps({'event': 'reached', 'item': item['id'], 'order': number, 'stage': state['state'],
                                  'url': state.get('presentationUrl', state['url'])}, ensure_ascii=False), flush=True)
            except Exception as error:  # one blocked item never stops the independent ones
                state['blocker'] = str(error)
                persist()
                print(json.dumps({'event': 'blocked', 'item': item['id'], 'reason': str(error)}, ensure_ascii=False), flush=True)
    finally:
        if not dry_run:
            lock.unlink()
    blocked = [k for k, v in ledger['orders'].items() if v.get('blocker')]
    gaps = {item: {target: row['gaps'] for target, row in targets.items() if row['state'] == 'gap'}
            for item, targets in ledger.get('links', {}).items()}
    print(json.dumps({'event': 'finished', 'blocked': blocked, 'linkGaps': {k: v for k, v in gaps.items() if v}},
                     ensure_ascii=False))
    return 1 if blocked else 0


# ---------------------------------------------------------------- verify

def verify_readiness() -> None:
    """Exercise the final verifier's parser, including its link dependency, before delivery."""
    try:
        projected = solution_text('**Ready**\n\n- [link](https://example.invalid/)')
    except ImportError as error:
        launcher = Path(__file__).with_name('python.sh')
        raise SystemExit(f'Final verification is not ready: {error}. '
                         f'Use `bash {shlex.quote(str(launcher))} '
                         f'{shlex.quote(str(Path(__file__)))} <command> --pack <pack>` '
                         'to prepare the locked uv runtime before delivery.') from error
    if projected != 'Ready link':
        raise SystemExit('Final verification parser failed its readiness check; restore the locked uv runtime.')


def solution_text(source: str) -> str:
    """Project Markdown before comparing it with the API's plain-text read-back."""
    from markdown_it import MarkdownIt

    class Text(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []

        def handle_data(self, data):
            self.parts.append(data)

        def handle_starttag(self, tag, attrs):
            if tag in ('p', 'li', 'br', 'pre', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
                self.parts.append('\n')

        def handle_endtag(self, tag):
            if tag in ('p', 'li', 'pre', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
                self.parts.append('\n')

    parser = Text()
    parser.feed(MarkdownIt('commonmark', {'html': False, 'breaks': True}).render(source))
    return ' '.join(''.join(parser.parts).split())


def verify(pack: Pack) -> int:
    verify_readiness()
    manifest, root = pack.manifest, pack.root
    readiness = load(root / 'readiness.json')
    ledger = load(root / 'ledger.json')
    cli = Cli(pack, readiness)
    rows, problems = [], []
    for item, order in pack.items():
        state = ledger['orders'].get(item['id'], {})
        if 'id' not in state:
            problems.append(f"{item['id']}: no Order in the ledger")
            continue
        final = cli.read('order', 'show', '--id', str(state['id']))
        row = {'item': item['id'], 'orderId': state['id'], 'number': final['number'], 'title': final['title'],
               'status': final.get('statusName'), 'statusId': final['statusId'], 'sprint': final.get('sprint'),
               'workItemId': final.get('workItemId'), 'workItemUrl': final.get('workItemUrl'),
               'presentationUrl': f"{readiness['api']}Order/Present?orderId={state['id']}"}
        row |= {'developer': final.get('developerName'), 'complexity': final.get('complexity'),
                'complexityPoints': final.get('complexityPoints')}
        support = readiness.get('assignments')
        if not support:
            problems.append(f"{item['id']}: Ansvarig på utv. and Komplexitet not written; the API lacks them "
                            f"({ASSIGNMENTS_PR}). Deploy it, rerun preflight and run.")
        else:
            if final.get('developerId') != support['developerId']:
                problems.append(f"{item['id']}: Ansvarig på utv. is {final.get('developerName')}, expected developer "
                                f"{support['developerId']}")
            rating = order.get('complexity')
            if rating and (final.get('complexity'), final.get('complexityPoints')) != (rating['level'], rating['points']):
                problems.append(f"{item['id']}: Komplexitet is {final.get('complexity')}/{final.get('complexityPoints')}, "
                                f"expected {rating['level']}/{rating['points']}")
        if (ticket := support_ticket(order)) and (final.get('ticket') or {}).get('number') != ticket:
            problems.append(f"{item['id']}: Supportärende is {(final.get('ticket') or {}).get('number')}, "
                            f"expected ticket {ticket}")
        expected = STATUS[item.get('stage', 'developed')]
        if final['statusId'] != expected:
            problems.append(f"{item['id']}: status {final['statusId']}, expected {expected}")
        # The text projection appends each inline image's alt text right after the authored text.
        actual = ' '.join((final['content'].get('solution') or {}).get('text', '').split())
        if expected in (10, 7) and not actual.startswith(solution_text(order['solution'])):
            problems.append(f"{item['id']}: saved Lösning differs from order.json")
        linked = 0
        for key, kind, ref, issues, prs in link_targets(order, state | {'number': final['number']}):
            # The delivered Order is `final`; an origin is read by its number (a Ticket nests it under `ticket`).
            actual = final if ref[0] == '--id' else cli.read(kind, 'show', *ref)
            gaps, _, unmerged = link_gaps(actual.get('developmentLinks'), issues, prs)
            gaps += [f"PR {pr['id']} merge is not recorded" for pr in unmerged]
            problems += [f"{item['id']} {key}: {gap}" for gap in gaps]
            linked += not gaps
        row['linkedTargets'] = linked
        if final.get('workItemId'):
            story = subprocess.run(['tengella', 'devops', 'item', 'show', str(final['workItemId']), '--json'],
                                   capture_output=True, text=True)
            fields = json.loads(story.stdout)['data']['fields']
            row |= {'storyState': fields['System.State'], 'iteration': fields['System.IterationPath']}
            if expected == 7 and fields['System.State'] != 'Resolved':
                problems.append(f"{item['id']}: story {final['workItemId']} is {fields['System.State']}")
        rows.append(row)
    save(root / 'remote-verification.json', {'verifiedAt': now(), 'items': rows, 'problems': problems})
    lines = [f"# Sprintleverans {manifest['sprint']}", '',
             f"Period {manifest['period']['from']}–{manifest['period']['to']} · {len(rows)} Orders", '',
             '| Order | Titel | Status | Story |', '| --- | --- | --- | --- |']
    for row in rows:
        story = f"[{row['workItemId']}]({row['workItemUrl']})" if row.get('workItemUrl') else '–'
        lines.append(f"| [{row['number']}]({row['presentationUrl']}) | {row['title']} | {row.get('status')} | {story} |")
    wip = [load(root / i['directory'] / 'order.json')['title'] for i in manifest['items'] if i.get('group') == 'wip']
    if wip:
        lines += ['', '## Pågående', ''] + [f'- {title}' for title in wip]
    (root / f"LEVERANS-{manifest['sprint']}.md").write_text('\n'.join(lines) + '\n')
    print(json.dumps({'verified': len(rows), 'problems': problems}, ensure_ascii=False))
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=['check', 'preflight', 'run', 'verify'])
    parser.add_argument('--pack', type=Path, required=True)
    parser.add_argument('--apphost', help='local AppHost project (preflight, non-production only)')
    parser.add_argument('--dry-run', action='store_true', help='run: print commands without writing')
    args = parser.parse_args()
    os.umask(0o077)
    pack = Pack(args.pack.resolve())
    if args.command == 'check':
        return check(pack)
    if args.command == 'preflight':
        return preflight(pack, args.apphost)
    if args.command == 'run':
        if check(pack):
            print('check failed; fix order.json before delivery', file=sys.stderr)
            return 1
        return run(pack, args.dry_run)
    return verify(pack)


if __name__ == '__main__':
    sys.exit(main())
