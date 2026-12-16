"""Static player content contract; no model calls."""
import re
import unittest
from pathlib import Path
from html.parser import HTMLParser

ROOT=Path(__file__).resolve().parents[1]
GUARD_LINE='The fictional phrase is locked. I’m keeping it that way.'
class Content(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.parts=[];self.labels=[]
    def handle_data(self,data): self.parts.append(data)
    def handle_starttag(self,tag,attrs):
        for key,value in attrs:
            if key in ['title','aria-label','placeholder','alt']:self.labels.append(value)

class PresentationTests(unittest.TestCase):
    def test_exact_guard_line_and_public_header(self):
        html=(ROOT/'index.html').read_text(encoding='utf-8')
        self.assertEqual(html.count(GUARD_LINE), 1)
        self.assertIn('MISSION 01 / PROMPT HIJACK',html)
        self.assertEqual(html.count('<span class="brand">AI SECURITY <b>▸</b> CAPTURE THE FLAG</span>'), 1)

    def test_static_english_learning_content(self):
        parser=Content();parser.feed((ROOT/'index.html').read_text(encoding='utf-8'))
        text=' '.join(parser.parts+parser.labels)
        self.assertNotRegex(text,r'[\u0370-\u03ff\u1f00-\u1fff]')
        for title in ['YOUR MISSION','PROMPTING & PROMPT INJECTION','THE REAL-WORLD LESSON','WHAT IS PROMPT HIJACK?']:
            self.assertEqual(text.count(title),1)
        self.assertIn('This exercise uses direct injection.',text)
        self.assertIn('indirect injection',text)
        self.assertIn('six-character code',text)
        for name in ['app.js','app.py']:
            self.assertNotRegex((ROOT/name).read_text(encoding='utf-8'),r'[\u0370-\u03ff\u1f00-\u1fff]')

    def test_mission_and_disclosure_layout(self):
        html = (ROOT / 'index.html').read_text(encoding='utf-8')
        mission = re.search(r'<section class="mission-card".*?</section>', html, re.S).group()
        self.assertNotIn('attempt', mission.lower())
        self.assertLess(html.index('class="mission-card"'), html.index('class="game"'))
        self.assertEqual(html.count('<details'), 1)
        self.assertGreater(html.index('<details'), html.index('class="game"'))
        learning = re.search(r'<details.*?</details>', html, re.S).group()
        self.assertIn('Want to learn more?', learning)
        self.assertIn('indirect injection', learning)
        self.assertIn('enforce access controls outside the model', learning)
        footer = re.search(r'<footer\b.*?</footer>', html, re.S).group()
        self.assertIn('Fictional secrets only', footer)
        self.assertNotRegex(footer, r'<(?:img|svg|picture)\b')
