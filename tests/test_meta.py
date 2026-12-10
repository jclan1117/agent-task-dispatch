"""Meta test: walk every test class in the tests package and confirm it inherits DispatchTestCase."""
import importlib
import pkgutil
import unittest

import tests as tests_pkg

from tests.helpers import DispatchTestCase


class AllTestClassesInheritBaseTest(DispatchTestCase):
    def test_all_test_classes_inherit_base(self):
        bad = []
        for info in pkgutil.walk_packages(tests_pkg.__path__, prefix=tests_pkg.__name__ + "."):
            module = importlib.import_module(info.name)
            for obj in vars(module).values():
                if (isinstance(obj, type) and issubclass(obj, unittest.TestCase)
                        and obj.__module__ == info.name and obj is not DispatchTestCase
                        and not issubclass(obj, DispatchTestCase)):
                    bad.append(f"{info.name}.{obj.__name__}")
        self.assertEqual(bad, [])
