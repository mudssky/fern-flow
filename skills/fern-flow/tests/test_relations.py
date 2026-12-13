"""任务关系、交付条件与只读快照回归。"""

import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    from relations import delivered, deps, ready, relink, validate
    from storage import new_task
finally:
    sys.path.pop(0)


def task(*, parent=None, children=(), depends=(), status='planning', resolution=None):
    return {'parent': parent, 'children': list(children), 'status': status,
            'meta': {'external': 7, 'fernflow': {'resolution': resolution,
                                                'depends_on': list(depends)}}}


class RelationTests(unittest.TestCase):
    def test_creation_reparent_detach_and_dependency_replacement(self):
        records = {'old': task(status='in_progress'), 'new': task(),
                   'item': new_task('子项', 'item', '交付'),
                   'history': task(status='completed')}
        archived = {'history'}

        def change(parent, depends_on):
            before = deepcopy(records)
            updates = relink(records, archived, 'item', parent=parent, depends_on=depends_on)
            self.assertEqual(records, before)
            self.assertEqual(updates['item']['parent'], parent)
            self.assertEqual(deps(updates['item']), depends_on)
            records.update(updates)
            return set(updates)

        self.assertEqual(change(None, []), {'item'})
        self.assertEqual(change('old', ['history']), {'old', 'item'})
        ready(records, 'item', finishing=False)
        self.assertEqual(change('new', ['old']), {'old', 'new', 'item'})
        self.assertEqual(records['old']['children'], [])
        self.assertEqual(records['new']['children'], ['item'])
        self.assertEqual(records['new']['meta']['external'], 7)
        self.assertEqual(change(None, []), {'new', 'item'})
        self.assertEqual(records['new']['children'], [])

    def test_reject_edits_to_closed_nodes_and_failed_relinks_are_non_mutating(self):
        records = {'p': task(children=['c']), 'c': task(parent='p'),
                   'done': task(status='completed'), 'frozen': task()}
        before = deepcopy(records)
        for name, parent, depends in [('done', None, []), ('frozen', 'c', []),
                                      ('c', 'done', []), ('c', 'frozen', []),
                                      ('c', 'absent', []), ('c', 'p', ['absent']),
                                      ('c', 'p', ['done', 'done']), ('c', 'p', ['p']),
                                      ('p', 'c', []), ('p', 'p', [])]:
            with self.subTest(name=name, parent=parent, depends=depends):
                with self.assertRaises(ValueError):
                    relink(records, {'frozen'}, name, parent=parent, depends_on=depends)
                self.assertEqual(records, before)
        records['p']['status'] = 'completed'
        with self.assertRaises(ValueError):
            relink(records, set(), 'c', parent=None, depends_on=[])

    def test_only_check_relevant_records_and_detect_one_way_links(self):
        records = {'ok': task(), 'broken': task(children=['missing']),
                   'orphan': task(parent='gone'), 'blocked': task(depends=['absent'])}
        validate(records, 'ok')
        for name in ('broken', 'orphan', 'blocked', 'missing'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate(records, name)
        for other in (task(parent='ok'), task(children=['ok'])):
            pair = {'ok': task(), 'other': other}
            for name in pair:
                with self.subTest(name=name, other=other), self.assertRaises(ValueError):
                    validate(pair, name)

    def test_hierarchy_dependency_and_mixed_cycles(self):
        cases = [
            {'a': task(parent='b', children=['b']), 'b': task(parent='a', children=['a'])},
            {'a': task(depends=['b']), 'b': task(depends=['a'])},
            {'a': task(children=['b']), 'b': task(parent='a', children=['c']),
             'c': task(parent='b', depends=['a'])},
            {'a': task(children=['b']), 'b': task(parent='a', depends=['c']),
             'c': task(depends=['a'])},
        ]
        for records in cases:
            with self.subTest(records=records), self.assertRaises(ValueError):
                validate(records, 'a')

    def test_start_needs_dependencies_finish_needs_all_descendants(self):
        records = {'a': task(children=['b'], depends=['base']), 'base': task(),
                   'b': task(parent='a', children=['c'], status='completed'),
                   'c': task(parent='b', status='in_progress')}
        with self.assertRaises(ValueError):
            ready(records, 'a', finishing=False)
        records['base']['status'] = 'completed'
        ready(records, 'a', finishing=False)
        with self.assertRaises(ValueError):
            ready(records, 'a', finishing=True)
        records['c']['status'] = 'completed'
        ready(records, 'a', finishing=True)
        self.assertFalse(delivered(records['a']))
        self.assertTrue(delivered({'status': 'completed'}))
        for reason in ('cancelled', 'superseded'):
            records['c']['meta']['fernflow']['resolution'] = reason
            self.assertFalse(delivered(records['c']))
            with self.assertRaises(ValueError):
                ready(records, 'a', finishing=True)
            with self.assertRaises(ValueError):
                ready({'x': task(depends=['c']), 'c': task(status='completed', resolution=reason)},
                      'x', finishing=False)

    def test_deep_tree_uses_no_python_recursion(self):
        depth = 1100
        records = {str(i): task(parent=str(i - 1) if i else None,
                                children=[str(i + 1)] if i + 1 < depth else [],
                                status='completed') for i in range(depth)}
        ready(records, '0', finishing=True)
