"""Shared steps for the tests of the interface, using Streamlit's own test tool."""

import json
import logging
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"


class UiTestCase(unittest.TestCase):
    def setUp(self):
        # Without a browser, Streamlit logs harmless warnings about its context.
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.app = AppTest.from_file(str(APP), default_timeout=60).run()

    def check_no_crash(self):
        self.assertEqual([e.value for e in self.app.exception], [])

    def go_to(self, page, **tabs):
        """Open a page, and optionally tabs, such as go_to('Explore', explore_tab='...')."""
        for key, name in tabs.items():
            self.app.session_state[key] = name
        self.app.session_state["go_to"] = page
        self.app.run()
        self.check_no_crash()

    def page(self):
        return self.app.title[0].value

    def upload(self, content, name="data.csv"):
        """Upload a file on the Upload page."""
        self.go_to("Upload")
        self.app.file_uploader[0].set_value((name, content, "text/csv")).run()
        self.check_no_crash()

    def widget(self, kind, label):
        return next(w for w in getattr(self.app, kind) if w.label == label)

    def labels(self, kind):
        return [w.label for w in getattr(self.app, kind)]

    def set(self, kind, label, value):
        self.widget(kind, label).set_value(value).run()
        self.check_no_crash()

    def click(self, label):
        self.widget("button", label).click().run()
        self.check_no_crash()

    def convert(self, column):
        """Convert a column to the suggested type on the Cleaning page."""
        self.go_to("Cleaning")
        self.set("selectbox", "Column", column)
        self.click("Preview")
        self.click("Apply conversion")

    def cards(self):
        return {m.label: m.value for m in self.app.metric}

    def text(self):
        """Return all messages and texts as one text."""
        parts = [*self.app.caption, *self.app.info, *self.app.warning, *self.app.markdown]
        return "\n".join(part.value for part in parts)

    def select_in_chart(self, key, **point):
        """Click a point of a chart. The test tool has no own way to do this."""
        chart = next(c for c in self.app.get("plotly_chart") if key in c.proto.id)
        states = self.app._tree.get_widget_states()
        state = states.widgets.add()
        state.id = chart.proto.id
        state.string_value = json.dumps(
            {"selection": {"points": [point], "point_indices": [0], "box": [], "lasso": []}}
        )
        self.app._run(states)
        self.check_no_crash()
