import importlib.util
import contextlib
import hashlib
import io
import json
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('deliver', Path(__file__).with_name('deliver.py'))
deliver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deliver)


class MarkdownCheckTests(unittest.TestCase):
    def test_all_dry_run_writes_request_markdown(self):
        for existing in (False, True):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                item = dict(id='one', group='done', selected=True, directory='orders/one', stage='developed')
                if existing:
                    item['existingOrderId'] = 42
                manifest = dict(environment='development', sprint=183, items=[item],
                                choices=dict(requireCustomerAccept=False, shouldBeInvoiced=False))
                (root / 'orders/one').mkdir(parents=True)
                (root / 'manifest.json').write_text(json.dumps(manifest))
                (root / 'orders/one/order.json').write_text(json.dumps(dict(title='Test', solution='Klart.')))
                (root / 'readiness.json').write_text(json.dumps(dict(
                    duplicates=dict(matches=[]), fingerprint='local', utvTypeId=1, handlerId=1, api='https://example.com/')))
                output = io.StringIO()
                with patch.object(deliver.Cli, 'read', return_value=dict(
                    id=42, number='42', revision='REV', statusId=1)), contextlib.redirect_stdout(output):
                    self.assertEqual(0, deliver.run(deliver.Pack(root), dry_run=True))
                writes = [shlex.split(line[4:]) for line in output.getvalue().splitlines() if line.startswith('DRY ')]
                narratives = [args for args in writes if args[2] in ('create', 'update')]
                self.assertEqual(2, len(narratives))
                for args in narratives:
                    self.assertEqual('markdown', args[args.index('--format') + 1])
                self.assertFalse((root / 'ledger.json').exists())

    def dry_run(self, stage, live, ledger=None, files=None, links=None):
        """Dry-run one existing Order with assignments supported; return (writes, field files)."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = dict(id='one', group='done', selected=True, directory='orders/one', stage=stage,
                        existingOrderId=42)
            manifest = dict(environment='development', sprint=184, items=[item],
                            choices=dict(requireCustomerAccept=False, shouldBeInvoiced=False))
            (root / 'orders/one').mkdir(parents=True)
            (root / 'manifest.json').write_text(json.dumps(manifest))
            (root / 'orders/one/order.json').write_text(json.dumps(dict(
                title='Test', solution='Klart.', complexity=dict(level='Medel', points=4, reason='Tre PR.'),
                **({'developmentLinks': links} if links else {}))))
            (root / 'readiness.json').write_text(json.dumps(dict(
                duplicates=dict(matches=[]), fingerprint='local', utvTypeId=1, handlerId=14, api='https://example.com/',
                assignments=dict(developerId=14, complexities={'Låg': 1, 'Medel': 2}), tickets={'10048': 46170})))
            if ledger:
                (root / 'ledger.json').write_text(json.dumps(ledger))
            for name, value in (files or {}).items():
                (root / 'orders/one/execution').mkdir(exist_ok=True)
                (root / 'orders/one/execution' / name).write_text(json.dumps(value))
            output = io.StringIO()
            with patch.object(deliver.Cli, 'read', return_value=dict(
                    id=42, number='42', revision='LIVE', statusId=deliver.STATUS[stage], **live)), \
                    contextlib.redirect_stdout(output):
                self.assertEqual(0, deliver.run(deliver.Pack(root), dry_run=True))
            lines = output.getvalue().splitlines()
            writes = [shlex.split(line[4:]) for line in lines if line.startswith('DRY tengella')]
            fields = [json.loads(line[len('DRY fields '):]) for line in lines if line.startswith('DRY fields')]
            return writes, fields

    def test_run_writes_developer_and_complexity_that_differ(self):
        writes, fields = self.dry_run('created', dict(developerId=None, complexityId=2, complexityPoints=None))
        self.assertEqual([{'developerId': 14, 'complexityPoints': 4}], fields)
        assign = [w for w in writes if any('assign-' in a for a in w)]
        self.assertEqual(1, len(assign))
        self.assertNotIn('--format', assign[0])

    def test_delivered_order_is_backfilled_only_when_it_differs(self):
        ledger = dict(operations=[], orders=dict(one=dict(title='Test', state='developed', id=42,
                                                          content=dict(title='Test', solution='Klart.'))))
        writes, fields = self.dry_run('developed', dict(developerId=None, complexityId=None, complexityPoints=None),
                                      ledger)
        self.assertEqual([{'developerId': 14, 'complexityId': 2, 'complexityPoints': 4}], fields)
        self.assertEqual(['order', 'update'], writes[0][1:3])
        self.assertEqual('LIVE', writes[0][writes[0].index('--expected-revision') + 1])
        self.assertEqual(1, len(writes))
        writes, fields = self.dry_run('developed', dict(developerId=14, complexityId=2, complexityPoints=4), ledger)
        self.assertEqual(([], []), (writes, fields))

    def test_delivered_order_gets_only_changed_narrative(self):
        ledger = dict(operations=[], orders=dict(one=dict(title='Test', state='developed', id=42,
                                                          content=dict(title='Test', solution='Förut.'))))
        writes, _ = self.dry_run('developed', dict(developerId=14, complexityId=2, complexityPoints=4), ledger)
        self.assertEqual(1, len(writes))
        self.assertEqual(['order', 'update', '--format', 'markdown'], writes[0][1:5])
        self.assertEqual('LIVE', writes[0][writes[0].index('--expected-revision') + 1])

    def test_narrative_sent_before_the_content_record_is_not_resent(self):
        # dispatch saves each step's result as <step>.json, so the request it sent lives in <step>-request.json.
        ledger = dict(operations=[], orders=dict(one=dict(title='Test', state='developed', id=42)))
        files = {'create-request.json': dict(content=dict(title='Test')),
                 'update-late-request.json': dict(content=dict(solution='Klart.')),
                 'update-late.json': dict(command='order update', data=dict(orderId=42))}
        writes, _ = self.dry_run('developed', dict(developerId=14, complexityId=2, complexityPoints=4), ledger, files)
        self.assertEqual([], writes)

    def test_supportarende_is_the_single_ticket_origin_and_never_overwritten(self):
        ticket = dict(kind='ticket', number='10048', issues=['DEV-329'])
        self.assertEqual('10048', deliver.support_ticket(dict(developmentLinks=dict(origins=[ticket]))))
        self.assertIsNone(deliver.support_ticket(dict(developmentLinks=dict(origins=[
            ticket, dict(kind='ticket', number='10049', issues=['DEV-329'])]))))
        self.assertIsNone(deliver.support_ticket(dict(developmentLinks=dict(origins=[
            dict(kind='order', number='3045', issues=['DEV-329'])]))))
        ledger = dict(operations=[], orders=dict(one=dict(title='Test', state='developed', id=42,
                                                          content=dict(title='Test', solution='Klart.'))))
        assigned = dict(developerId=14, complexityId=2, complexityPoints=4)
        _, fields = self.dry_run('developed', dict(assigned, ticket=None), ledger, links=links())
        self.assertEqual([{'ticketId': 46170}], fields)
        _, fields = self.dry_run('developed', dict(assigned, ticket=dict(id=46170, number='10048')), ledger, links=links())
        self.assertEqual([], fields)
        _, fields = self.dry_run('developed', dict(assigned, ticket=dict(id=1, number='9')), ledger, links=links())
        self.assertEqual([], fields)

    def test_complexity_rating_is_checked(self):
        order = dict(complexity=dict(level='Mellan', points=0, reason=''))
        problems = ' '.join(deliver.lint(order, Path('.')))
        for text in ('complexity.level', 'complexity.points', 'complexity.reason'):
            self.assertIn(text, problems)
        self.assertNotIn('unknown fields', problems)

    def test_solution_readback_projects_markdown(self):
        self.assertEqual('Uppgifter ligger kvar. Fokus behålls', deliver.solution_text(
            '**Uppgifter** ligger kvar.\n\n- Fokus behålls'))

    def test_markdown_sources_and_bullets_pass(self):
        order = dict(title='Bevara uppgifter', purpose='Att behålla uppgifter.',
                     customerNeed='Personal förlorade sina uppgifter.',
                     howIsItSolvedToday='De skriver in allt igen.',
                     solution='Uppgifterna ligger kvar.\n\n- Fokus behålls',
                     implementationDetails='Källor:\n- [PR 42](https://example.com/pr/42)',
                     note='Sprint 183, arbete 1 till 12 nov 2026')
        self.assertEqual([], deliver.lint(order, Path('.')))

    def test_sources_still_belong_in_bullets(self):
        order = dict(implementationDetails='[Källa](https://example.com)')
        self.assertTrue(any('outside a bullet' in p for p in deliver.lint(order, Path('.'))))

    def test_image_dimensions_allow_1280_stills_and_reject_narrow_or_tall(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = dict(title='Bevara uppgifter', purpose='Att behålla uppgifter.',
                        customerNeed='Personal förlorade sina uppgifter.',
                        howIsItSolvedToday='De skriver in allt igen.',
                        solution='Uppgifterna ligger kvar.',
                        implementationDetails='Källor:\n- [PR 42](https://example.com/pr/42)',
                        note='Sprint 185, arbete 25 nov till 8 dec 2026')
            for name, dims, ok in [('still.png', (1280, 720), True),
                                   ('narrow.png', (1100, 700), False),
                                   ('tall.png', (1280, 2000), False)]:
                path = root / name
                header = (b'\x89PNG\r\n\x1a\n' + (13).to_bytes(4, 'big') + b'IHDR'
                          + dims[0].to_bytes(4, 'big') + dims[1].to_bytes(4, 'big') + b'\x08\x06\x00\x00\x00')
                path.write_bytes(header + b'\x00' * 12)
                order = dict(base, images=[dict(path=name, field='solution', alt='Testbild.')])
                problems = deliver.lint(order, root)
                self.assertEqual(ok, not problems, f'{name} {dims}: {problems}')


ISSUE_ID = '11111111-2222-4333-8444-555555555555'
REPO_ID = '66666666-7777-4888-9999-000000000000'
SHA = 'a' * 40


def links(merge=True):
    pr = dict(id=6617, repositoryId=REPO_ID, project='Tengella', repository='skills', issue='DEV-329',
              title='feat(skills): record development links on issue origins')
    if merge:
        pr['merge'] = dict(commit=SHA, mergedAt='2026-12-08T10:14:03+01:00')
    return dict(issues=[dict(key='DEV-329', id=ISSUE_ID, title='Record origin links')], pullRequests=[pr],
                origins=[dict(kind='ticket', number='10048', issues=['DEV-329'])])


def readback(issue=True, pr_issue='DEV-329', merge=None, titled=True):
    rows = []
    if issue:
        rows.append(dict(id=1, kind='linearIssue', direct=True, linearIssue=dict(issueId=ISSUE_ID.upper()),
                         title='Record origin links' if titled else None))
    if pr_issue:
        rows.append(dict(id=2, kind='pullRequest', direct=True,
                         title='feat(skills): record development links on issue origins' if titled else None,
                         pullRequest=dict(repositoryId=REPO_ID, pullRequestId=6617),
                         issue=dict(identifier=pr_issue), merge=merge and dict(commitId=merge)))
    return rows


class DevelopmentLinkTests(unittest.TestCase):
    def test_link_shape_is_checked(self):
        self.assertEqual([], deliver.lint_links(links()))
        broken = links()
        broken['issues'][0].update(id='DEV-329', title='')
        del broken['pullRequests'][0]['title']
        broken['pullRequests'][0].update(issue='DEV-1', merge=dict(commit='abc', mergedAt='2026-12-08T10:14:03'))
        broken['origins'][0].update(kind='customer', issues=['DEV-2'])
        problems = ' '.join(deliver.lint_links(broken))
        for text in ('Linear issue UUID', 'Linear title', 'PR title', 'not in developmentLinks.issues',
                     '40-character commit', 'kind ticket'):
            self.assertIn(text, problems)
        self.assertNotIn('unknown fields', ' '.join(deliver.lint(dict(developmentLinks=links()), Path('.'))))

    def test_kallor_keeps_only_sources_without_a_link(self):
        details = ('Källor:\n- [Ärende 35734 i CCS](https://ccs.tengella.se/Ticket/Edit?ticketId=46172)\n'
                   '- [DEV-3291](https://linear.app/tengella/issue/DEV-3291)\n'
                   '- [PR 6617](https://dev.azure.com/tengella/Tengella/_git/skills/pullrequest/6617)')
        problems = [p for p in deliver.lint(dict(implementationDetails=details, developmentLinks=links()), Path('.'))
                    if 'Utvecklingsarbete' in p]
        self.assertEqual(1, len(problems))
        self.assertIn('PR 6617', problems[0])

    def test_gaps_name_missing_conflicting_and_unmerged_links(self):
        expected = links()
        issues, prs = expected['issues'], expected['pullRequests']
        self.assertEqual(([], [prs[0]]), deliver.link_gaps(readback(), issues, prs)[::2])
        self.assertEqual([], deliver.link_gaps(readback(merge=SHA), issues, prs)[0])
        self.assertEqual(['DEV-329 is not linked', 'PR 6617 is not linked'],
                         deliver.link_gaps(readback(False, None), issues, prs)[0])
        self.assertIn('delivers DEV-9', deliver.link_gaps(readback(pr_issue='DEV-9'), issues, prs)[0][0])
        self.assertIn('merge b', deliver.link_gaps(readback(merge='b' * 40), issues, prs)[0][0])
        self.assertEqual(['DEV-329 title is not set', 'PR 6617 title is not set'],
                         deliver.link_gaps(readback(merge=SHA, titled=False), issues, prs)[0])

    def pack(self, directory, ledger, authorized=True):
        root = Path(directory)
        item = dict(id='one', group='done', selected=True, directory='orders/one', stage='developed')
        (root / 'orders/one').mkdir(parents=True)
        (root / 'manifest.json').write_text(json.dumps(dict(
            environment='development', sprint=185, items=[item],
            authorization=dict(orderWrites=True, developmentLinks=authorized),
            choices=dict(requireCustomerAccept=False, shouldBeInvoiced=False))))
        (root / 'orders/one/order.json').write_text(json.dumps(dict(title='Test', solution='Klart.',
                                                                    developmentLinks=links())))
        (root / 'readiness.json').write_text(json.dumps(dict(
            duplicates=dict(matches=[]), fingerprint='local', utvTypeId=1, handlerId=1,
            api='https://example.com/', linkWrites=True)))
        if ledger:
            (root / 'ledger.json').write_text(json.dumps(ledger))
        return root

    def test_dry_run_links_the_order_and_its_ticket(self):
        with tempfile.TemporaryDirectory() as directory:
            output = io.StringIO()
            with patch.object(deliver.Cli, 'read', return_value=dict(id=42, number='42', revision='R', statusId=1)), \
                    contextlib.redirect_stdout(output):
                self.assertEqual(0, deliver.run(deliver.Pack(self.pack(directory, None)), dry_run=True))
        writes = [shlex.split(line[4:]) for line in output.getvalue().splitlines() if line.startswith('DRY tengella')]
        linked = [w for w in writes if w[2] == 'development-link']
        self.assertEqual(['order', 'order', 'order', 'ticket', 'ticket', 'ticket'], [w[1] for w in linked])
        self.assertEqual(['ensure', 'ensure', 'record-merge'] * 2, [w[3] for w in linked])
        self.assertEqual(['--id', '0'], linked[0][4:6])
        self.assertEqual('10048', linked[3][4])
        pr = linked[1]
        self.assertEqual(('DEV-329', ISSUE_ID), (pr[pr.index('--linear-issue') + 1], pr[pr.index('--linear-issue-id') + 1]))
        self.assertEqual(['Record origin links', 'feat(skills): record development links on issue origins'],
                         [w[w.index('--title') + 1] for w in linked[:2]])

    def test_verified_targets_are_relinked_when_their_links_change(self):
        def linked(record):
            ledger = dict(operations=[], links=dict(one=record),
                          orders=dict(one=dict(title='Test', state='developed', id=42, number='3160',
                                               content=dict(title='Test', solution='Klart.'))))
            with tempfile.TemporaryDirectory() as directory:
                root = self.pack(directory, ledger)
                output = io.StringIO()
                with patch.object(deliver.Cli, 'read', return_value=dict(id=42, number='3160', revision='R',
                                                                         statusId=deliver.STATUS['developed'])), \
                        contextlib.redirect_stdout(output):
                    self.assertEqual(0, deliver.run(deliver.Pack(root), dry_run=True))
            return {shlex.split(line[4:])[1] for line in output.getvalue().splitlines()
                    if line.startswith('DRY tengella') and 'development-link' in line}
        self.assertEqual({'order', 'ticket'}, linked({'order-3160': dict(state='verified'),
                                                      'ticket-10048': dict(state='verified')}))
        expected = links()
        wants = {key: hashlib.sha256(json.dumps([issues, prs], sort_keys=True).encode()).hexdigest()[:12]
                 for key, _, _, issues, prs in deliver.link_targets(dict(developmentLinks=expected), dict(id=42, number='3160'))}
        self.assertEqual({'ticket'}, linked({'order-3160': dict(state='verified', want=wants['order-3160']),
                                             'ticket-10048': dict(state='verified', want='old')}))

    def test_readback_decides_and_merge_is_recorded_on_delivered_orders(self):
        ledger = dict(operations=[], orders=dict(one=dict(title='Test', state='developed', id=42, number='3160',
                                                          content=dict(title='Test', solution='Klart.'))))
        with tempfile.TemporaryDirectory() as directory:
            root = self.pack(directory, ledger)
            shows = iter([readback(), readback(merge=SHA), readback(pr_issue='DEV-9')])
            calls = []

            def write(cli, args, output):
                calls.append(args)
                # An uncertain ensure (exit 4) is accepted when the readback shows the link.
                return (4, dict(errors=['timeout'])) if args[3:4] == ['--id'] and '--pull-request' in args else \
                       (0, dict(data=dict(readbackVerified=True)))
            with patch.object(deliver.Cli, 'read', side_effect=lambda *a: dict(developmentLinks=next(shows))), \
                    patch.object(deliver.Cli, 'write', write), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(0, deliver.run(deliver.Pack(root), dry_run=False))
            saved = json.loads((root / 'ledger.json').read_text())['links']['one']
            self.assertEqual('verified', saved['order-3160']['state'])
            self.assertIn('delivers DEV-9', saved['ticket-10048']['gaps'][0])
            merge = next(a for a in calls if a[2] == 'record-merge')
            self.assertEqual(['--link-id', '2', '--commit', SHA], merge[5:9])
            self.assertIn('linkGaps', output.getvalue().splitlines()[-1])

    def test_preflight_does_not_count_delivered_orders_as_duplicates(self):
        ledger = dict(operations=[], orders=dict(one=dict(title='Test', state='developed', id=42, number='3160',
                                                          content=dict(title='Test', solution='Klart.'))))
        with tempfile.TemporaryDirectory() as directory:
            root = self.pack(directory, ledger)
            status = dict(data=dict(activeEnvironment=dict(
                name='development', api='https://example.com', fingerprint='F',
                sessionKey=f'tengella:operations:order:write {deliver.LINK_SCOPE}')))
            option = dict(items=[dict(id=1, label='UTV'), dict(id=14, label='Jesper')])

            def read(*args):
                if args[1] == 'options':
                    return option
                if args[1] == 'sprint':
                    return dict(exists=True, iterationPath='Sprint 185')
                if args[1] == 'list':
                    return dict(items=[dict(id=42, number='3160', title='Test', statusName='Utvecklad'),
                                       dict(id=43, number='3161', title='Test', statusName='Ny')])
                if args[:2] == ('ticket', 'show'):
                    return dict(ticket=dict(id=46170, number=args[2]))
                return {}
            manifest = json.loads((root / 'manifest.json').read_text())
            manifest['requester'] = 'Jesper'
            (root / 'manifest.json').write_text(json.dumps(manifest))
            with patch.object(deliver.subprocess, 'run', return_value=type('R', (), dict(stdout=json.dumps(status)))), \
                    patch.object(deliver.Cli, 'read', side_effect=read), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(1, deliver.preflight(deliver.Pack(root), None))
            readiness = json.loads((root / 'readiness.json').read_text())
            self.assertEqual([43], [m['orderId'] for m in readiness['duplicates']['matches']])
            self.assertEqual({'10048': 46170}, readiness['tickets'])

    def test_links_wait_for_authorization(self):
        ledger = dict(operations=[], orders=dict(one=dict(title='Test', state='developed', id=42, number='3160',
                                                          content=dict(title='Test', solution='Klart.'))))
        with tempfile.TemporaryDirectory() as directory:
            root = self.pack(directory, ledger, authorized=False)
            with patch.object(deliver.Cli, 'write') as write, contextlib.redirect_stdout(io.StringIO()):
                deliver.run(deliver.Pack(root), dry_run=False)
            write.assert_not_called()
            saved = json.loads((root / 'ledger.json').read_text())['links']['one']
            self.assertIn('not granted', saved['order-3160']['gaps'][0])


if __name__ == '__main__':
    unittest.main()
