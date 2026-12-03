from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'rosie_perception'))
from objects import ObjectCatalog


class ObjectCatalogTests(unittest.TestCase):
    def catalog(self, content):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name)/'catalog.yaml'
        path.write_text(content)
        return ObjectCatalog(path, session_id='run')

    def test_labels_categories_and_ids_are_consistent_and_session_scoped(self):
        path = Path(__file__).resolve().parents[1]/'config/object_catalog.yaml'
        catalog = ObjectCatalog(path, session_id='run1')
        self.assertEqual(catalog.classes,
                         ('Drinks', 'Cleaning supplies', 'Pantry items', 'Fruits', 'Snacks'))
        rows = [dict(class_id=80, class_name='Monster', track_id=5),
                dict(class_id=90, class_name='custom product', track_id=None)]
        catalog.attach(rows)
        self.assertEqual((rows[0]['name'], rows[0]['category'], rows[0]['object_id']),
                         ('monster', 'Drinks', 'run1:80:5'))
        self.assertEqual((rows[1]['name'], rows[1]['category'], rows[1]['object_id']),
                         ('custom product', 'unknown', None))
        catalog.attach(rows)
        self.assertEqual(rows[0]['object_id'], 'run1:80:5')
        ObjectCatalog(path, session_id='run2').attach(rows)
        self.assertEqual(rows[0]['object_id'], 'run2:80:5')

    def test_catalog_rejects_ambiguous_aliases_and_invalid_labels(self):
        for content in ('objects: []', 'objects: {bottle: {name: 1, class: container}}',
                        'objects: {bottle: {name: a, class: b}, garrafa: {name: c, class: d}}'):
            with self.assertRaises(ValueError):
                self.catalog(content)

    def test_official_classes_fix_the_spelling_and_reject_any_other_class(self):
        official = 'classes: [Drinks, Cleaning supplies]\n'
        rows = [dict(class_id=1, class_name='coke', track_id=1), dict(class_id=2, class_name='soap', track_id=2)]
        self.catalog(official + 'objects:\n  coke: {name: Coke, class: drinks}\n'
                                '  soap: {name: Soap, class: " CLEANING SUPPLIES "}\n').attach(rows)
        # The report always carries the official spelling, whatever was typed.
        self.assertEqual([(row['name'], row['category']) for row in rows],
                         [('Coke', 'Drinks'), ('Soap', 'Cleaning supplies')])
        with self.assertRaises(ValueError) as error:  # A typo must not reach the report.
            self.catalog(official + 'objects: {coke: {name: Coke, class: Drink}}')
        for expected in ('coke', 'Drink', 'Drinks, Cleaning supplies'):
            self.assertIn(expected, str(error.exception))
        for classes in ('[]', 'Drinks', '[Drinks, 3]', '[Drinks, ""]', '[Drinks, drinks]'):
            with self.assertRaises(ValueError):
                self.catalog(f'classes: {classes}\nobjects: {{}}')

    def test_classes_are_free_without_the_official_list_and_objects_may_be_empty(self):
        catalog = self.catalog('objects: {bottle: {name: bottle, class: anything}}')
        self.assertEqual(catalog.classes, ())
        self.assertEqual(catalog.labels['bottle']['category'], 'anything')
        # Every line commented out during the competition must not stop Vision.
        empty = self.catalog('classes: [Drinks]\nobjects:\n  # coke: {name: Coke, class: Drinks}\n')
        self.assertEqual((empty.classes, empty.labels), (('Drinks',), {}))

    def test_old_category_keys_are_rejected_with_the_rename_hint(self):
        # Silently ignoring an old key would send every object without a class.
        for content in ('categories: [Drinks]\nobjects: {}',
                        'objects: {coke: {name: Coke, category: Drinks}}'):
            with self.assertRaises(ValueError) as error:
                self.catalog(content)
            self.assertIn('classes:', str(error.exception))
            self.assertIn('class:', str(error.exception))
