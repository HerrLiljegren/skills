import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('collect', Path(__file__).with_name('collect.py'))
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)


def fake_png(path: Path, width: int, height: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (b'\x89PNG\r\n\x1a\n' + (13).to_bytes(4, 'big') + b'IHDR'
              + width.to_bytes(4, 'big') + height.to_bytes(4, 'big') + b'\x08\x06\x00\x00\x00')
    path.write_bytes(header + b'\x00' * 12)
    return path


class CollectionTests(unittest.TestCase):
    def test_project_pagination_follows_next_command_and_row_repository(self):
        pr = dict(id=42, repository='Cli', project='Tengella', title='DEV-72',
                  closedDate='2026-11-01T12:00:00Z', createdDate='2026-10-31T12:00:00Z',
                  sourceRef='refs/heads/test', targetRef='refs/heads/master')
        pages = [dict(pullRequests=[pr], collection=dict(hasMore=True,
                 nextCommand='tengella devops pr list --author me --status completed --cursor next --json')),
                 dict(pullRequests=[dict(pr, id=43, repository='Tengella_bare')], collection=dict(hasMore=False))]
        with patch.object(collect, 'tengella', side_effect=pages) as cli:
            rows = collect.completed_prs('me', datetime(2026, 11, 1, tzinfo=timezone.utc),
                                         datetime(2026, 11, 2, tzinfo=timezone.utc))
        self.assertEqual(['Cli', 'Tengella_bare'], [r['repository'] for r in rows])
        self.assertNotIn('--repository', cli.call_args_list[0].args)
        self.assertIn('--closed-after', cli.call_args_list[0].args)
        self.assertEqual(('devops', 'pr', 'list', '--author', 'me', '--status', 'completed', '--cursor', 'next'),
                         cli.call_args_list[1].args)

    def test_missing_continuation_fails_instead_of_returning_partial_results(self):
        with patch.object(collect, 'tengella', return_value=dict(pullRequests=[], collection=dict(hasMore=True))):
            with self.assertRaises(SystemExit):
                collect.completed_prs('me', datetime.now(timezone.utc), datetime.now(timezone.utc))

    def test_screenshots_scan_agent_artifacts_and_filter_noise(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ev = root / 'sprint-evidence'
            art = root / 'agent-artifacts'
            br = root / 'browser-artifacts'
            still = fake_png(art / 'tengella/dev-313/run/reviewer-still.png', 1280, 720)
            hero = fake_png(art / 'tengella/dev-286/hero.png', 2560, 1600)
            fake_png(art / 'tengella/dev-286/icon.png', 16, 16)
            fake_png(art / 'mobil/portrait.png', 1080, 2400)
            fake_png(art / 'tengella/dev-313/run/step-abcdef123456.png', 1280, 720)
            fake_png(art / 'tmp-sweep-2026-11-30/scratch.png', 1600, 900)
            ev_shot = fake_png(ev / 'custom.png', 900, 600)
            lead = fake_png(root / 'session-only/lead.png', 800, 500)
            now = datetime.now(timezone.utc)
            with patch.object(collect, 'EVIDENCE_DIR', ev), \
                    patch.object(collect, 'AGENT_ARTIFACTS_DIR', art), \
                    patch.object(collect, 'BROWSER_ARTIFACTS_DIR', br):
                rows = collect.screenshots(now - timedelta(hours=1), now + timedelta(hours=1), {str(lead)})
        by_path = {row['path']: row for row in rows}
        self.assertEqual({str(still), str(hero), str(ev_shot), str(lead)}, set(by_path))
        self.assertEqual('agent-artifacts', by_path[str(still)]['source'])
        self.assertEqual((1280, 720), (by_path[str(still)]['width'], by_path[str(still)]['height']))
        self.assertTrue(by_path[str(still)]['isReviewerStill'])
        self.assertFalse(by_path[str(hero)]['isReviewerStill'])
        self.assertTrue(by_path[str(ev_shot)]['fromEvidenceFolder'])
        self.assertEqual('session', by_path[str(lead)]['source'])


class SolvesTests(unittest.TestCase):
    def test_solves_takes_the_single_key_in_its_paragraph(self):
        description = ('**Solves:** Record links on origins.\n[DEV-329](https://linear.app/tengella/issue/DEV-329)'
                       '\n\n## Summary\nSee DEV-1.')
        self.assertEqual('DEV-329', collect.solves(description))
        self.assertIsNone(collect.solves('**Solves:** DEV-1 and DEV-2'))
        self.assertIsNone(collect.solves('## Summary\nDEV-3'))


if __name__ == '__main__':
    unittest.main()
