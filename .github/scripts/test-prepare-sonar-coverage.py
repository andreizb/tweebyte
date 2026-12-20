import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

spec = importlib.util.spec_from_file_location(
    "sonar_coverage", Path(__file__).with_name("prepare-sonar-coverage.py")
)
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)

JACOCO = """
<report name="service"><package name="ro/tweebyte/example">
<sourcefile name="Example.java">
<line nr="10" mi="0" ci="1" mb="1" cb="1"/>
<line nr="12" mi="1" ci="0" mb="0" cb="0"/>
</sourcefile></package></report>
"""


class TestSonarCoverage(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.old_dir = Path.cwd()
        os.chdir(self.workspace.name)
        self.addCleanup(os.chdir, self.old_dir)

    def test_distinguishes_same_java_package_and_file_across_stacks(self):
        modules = [Path("backend", stack, "gateway-service") for stack in ("async", "reactive")]
        for module in modules:
            source = module / "src/main/java/ro/tweebyte/example/Example.java"
            source.parent.mkdir(parents=True)
            source.touch()
            report = module / "target/site/jacoco/jacoco.xml"
            report.parent.mkdir(parents=True)
            report.write_text(JACOCO)

        result = Path("java.xml")
        coverage.java_coverage(modules, result)
        files = ET.parse(result).getroot().findall("file")
        self.assertEqual([f.attrib["path"].split("/")[1] for f in files], ["async", "reactive"])
        self.assertEqual(
            files[0][0].attrib,
            {"lineNumber": "10", "covered": "true", "branchesToCover": "2", "coveredBranches": "1"},
        )
        self.assertEqual(files[0][1].attrib, {"lineNumber": "12", "covered": "false"})
        (modules[0] / "src/main/java/ro/tweebyte/example/Example.java").unlink()
        with self.assertRaisesRegex(ValueError, "source path not found"):
            coverage.java_coverage(modules, result)

    def test_sonar_inventory_includes_new_reactive_provider_modules(self):
        modules = {module.as_posix() for module in coverage.java_modules()}
        expected = {
            "backend/reactive/sql-provider-spi",
            "backend/reactive/sql-provider-spring",
            "backend/reactive/quarkus-persistence",
            "backend/reactive/micronaut-persistence",
            "backend/reactive/hibernate-persistence",
        }
        self.assertTrue(expected.issubset(modules))

    def test_shared_compiler_input_keeps_one_line_and_branch_denominator(self):
        relative = Path("ro/tweebyte/example/Example.java")
        source = Path("backend/reactive/user-service/src/codec/java") / relative
        source.parent.mkdir(parents=True)
        source.touch()
        modules = [Path("backend/reactive", role + "-service") for role in ("user", "interaction")]
        for module in modules:
            inputs = module / "target/maven-status/maven-compiler-plugin/compile/default-compile/inputFiles.lst"
            inputs.parent.mkdir(parents=True)
            inputs.write_text(str(Path.cwd() / "backend/.." / source) + "\n")
            report = module / "target/site/jacoco/jacoco.xml"
            report.parent.mkdir(parents=True)
            report.write_text(JACOCO if module == modules[0] else JACOCO.replace('mb="1" cb="1"', 'mb="0" cb="2"'))
        result = Path("java.xml")
        coverage.java_coverage(modules, result)
        file, = ET.parse(result).getroot().findall("file")
        self.assertEqual(file.attrib["path"], str(source))
        self.assertEqual(len(file), 2)
        self.assertEqual((file[0].get("branchesToCover"), file[0].get("coveredBranches")), ("2", "2"))
        with self.subTest("incompatible compiler reports"):
            report.write_text(JACOCO.replace('mb="1"', 'mb="2"'))
            with self.assertRaisesRegex(ValueError, "Inconsistent branch count"):
                coverage.java_coverage(modules, result)
        with self.subTest("ambiguous checked-in sources"):
            other = modules[1] / "src/other/java" / relative
            other.parent.mkdir(parents=True)
            other.touch()
            inputs.write_text(str(source.resolve()) + "\n" + str(other.resolve()) + "\n")
            with self.assertRaisesRegex(ValueError, "Ambiguous JaCoCo source"):
                coverage.java_coverage(modules, result)

    def test_rewrites_frontend_path_relative_to_scan_root(self):
        src = Path("frontend/src/app/example.ts")
        src.parent.mkdir(parents=True)
        src.touch()
        report = Path("in.lcov")
        report.write_text("TN:\nSF:src/app/example.ts\nDA:1,0\nend_of_record\n")
        result = Path("out.lcov")
        coverage.frontend_coverage(report, result, Path.cwd())
        self.assertIn("SF:frontend/src/app/example.ts\nDA:1,0\n", result.read_text())

    def test_rejects_frontend_paths_outside_source_tree(self):
        Path("frontend").mkdir()
        Path("unrelated.ts").touch()
        report = Path("in.lcov")
        report.write_text("SF:../unrelated.ts\n")
        with self.assertRaisesRegex(ValueError, "Invalid frontend source path"):
            coverage.frontend_coverage(report, Path("out.lcov"), Path.cwd())


if __name__ == "__main__":
    unittest.main()
