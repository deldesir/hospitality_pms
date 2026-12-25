"""A French-speaking desk reads French: every sentence the server can show has its translation.

Read from the source, so it needs no site. The screens have their own files and tests under
`frontend`.
"""

import ast
import pathlib
import re
import unittest

APP = pathlib.Path(__file__).resolve().parents[1]
LEFT_OUT = {"tests", "demo", "patches", "setup"}
ENTRY = re.compile(r'^msgid ((?:"(?:[^"\\]|\\.)*"\n)+)msgstr ((?:"(?:[^"\\]|\\.)*"\n?)+)', re.M)


def french() -> dict:
	def joined(lines):
		return "".join(ast.literal_eval(line) for line in lines.splitlines())

	text = (APP / "locale" / "fr.po").read_text(encoding="utf-8")
	return {joined(source): joined(translation) for source, translation in ENTRY.findall(text)}


def sentences():
	"""Each text given to `_()` as it is written, with the file and line it stands on."""
	for path in sorted(APP.rglob("*.py")):
		if LEFT_OUT & set(path.relative_to(APP).parts):
			continue
		for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
			if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_" and node.args):
				continue
			if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
				yield node.args[0].value, f"{path.relative_to(APP)}:{node.lineno}"


class TestFrench(unittest.TestCase):
	def test_every_sentence_of_the_server_has_its_french(self):
		known = french()
		self.assertEqual({where: text for text, where in sentences() if not known.get(text)}, {})

	def test_a_translation_keeps_the_places_of_its_values(self):
		places = re.compile(r"\{\w*\}")
		wrong = {
			source: translation
			for source, translation in french().items()
			if translation and sorted(set(places.findall(source))) != sorted(set(places.findall(translation)))
		}
		wrong.pop("", None)
		self.assertEqual(wrong, {})
