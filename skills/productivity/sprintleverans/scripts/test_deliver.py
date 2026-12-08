import importlib.util
import contextlib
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

    def dry_run(self, stage, live, ledger=None):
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
                title='Test', solution='Klart.', complexity=dict(level='Medel', points=4, reason='Tre PR.'))))
            (root / 'readiness.json').write_text(json.dumps(dict(
                duplicates=dict(matches=[]), fingerprint='local', utvTypeId=1, handlerId=14, api='https://example.com/',
                assignments=dict(developerId=14, complexities={'Låg': 1, 'Medel': 2}))))
            if ledger:
                (root / 'ledger.json').write_text(json.dumps(ledger))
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
        ledger = dict(operations=[], orders=dict(one=dict(title='Test', state='developed', id=42)))
        writes, fields = self.dry_run('developed', dict(developerId=None, complexityId=None, complexityPoints=None),
                                      ledger)
        self.assertEqual([{'developerId': 14, 'complexityId': 2, 'complexityPoints': 4}], fields)
        self.assertEqual(['order', 'update'], writes[0][1:3])
        self.assertEqual('LIVE', writes[0][writes[0].index('--expected-revision') + 1])
        self.assertEqual(1, len(writes))
        writes, fields = self.dry_run('developed', dict(developerId=14, complexityId=2, complexityPoints=4), ledger)
        self.assertEqual(([], []), (writes, fields))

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


if __name__ == '__main__':
    unittest.main()
