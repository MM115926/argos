"""Voice without a microphone, speakers or models: the sound process is replaced."""
import io
import json
import os
import tarfile
import time
import unittest
from unittest import mock

import numpy as np
from PIL import Image

from argos import aloud, echo, ears, figures, guide, instant, overlay, sketch, sound, speech, voice
from argos.phrases import Phrases
from argos.server import App
from argos.sound import BLOCK, RATE
from argos.tools import ToolError, Toolbox
from tests.test_argos import Base, FakeModel


def until(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("it never happened")
        time.sleep(0.01)


class FakeWorker:
    def __init__(self, folder, home, on_event):
        self.on_event, self.orders = on_event, []

    def start(self):
        pass

    def call(self, method, *args):
        self.orders.append((method, *args))
        if method == "load":
            self.on_event("ready", 0.1)
        if method == "listen":
            self.on_event("microphone", args[0])

    def close(self):
        pass

    def said(self):
        return [order[2] for order in self.orders if order[0] == "say"]


class Voiced(Base):
    """Argos with the voice on, a simulated voice process and a simulated model."""

    def setUp(self):
        super().setUp()
        self.model = FakeModel()
        self.addCleanup(self.model.close)
        self.config.data["profiles"] = [{"name": "Test", "type": "openai", "url": self.model.url + "/v1",
                                         "model": "m", "context": 32000}]
        self.config.data["active"] = "Test"
        self.config.data["voice"].update(shortcut="", overlay=False)
        for patch in (mock.patch("argos.ears.Worker", FakeWorker), mock.patch("argos.speech.installed", return_value=True),
                      mock.patch.object(speech.Download, "missing", return_value=[]),
                      mock.patch.object(instant.Apps, "list", return_value=[("Notepad", "note"), ("Visual Studio Code", "code")]),
                      mock.patch("argos.sound.devices", return_value=["One", "Two"]), mock.patch("argos.desktop.beep")):
            patch.start()
            self.addCleanup(patch.stop)
        self.app = App(self.config)
        self.addCleanup(self.app.close)
        self.voice = self.app.voice
        self.voice.save({"enabled": True})
        self.worker = self.voice.worker
        self.spoken = self.worker.said

    def hear(self, text, held=False, same=None):
        self.voice._event("speech", True)
        self.voice._event("heard", text, 0.0, same, held)
        self.voice._event("speech", False)

    def finish_speaking(self):
        for number, text in list(self.voice.speaking.items()):
            self.voice._event("saying", number, text)
            self.voice._event("said", number)


class Talking(Voiced):
    def test_it_comes_back_as_it_was_left(self):
        self.voice.converse(True)
        self.app.close()
        again = App(self.config)
        self.addCleanup(again.close)
        self.assertEqual(again.voice.turn(), "off")
        again.voice.resume()
        self.assertTrue(again.voice.conversation)
        self.assertIn(("listen", True), again.voice.worker.orders)
        again.voice.save({"enabled": False})
        again.voice.resume()
        self.assertIsNone(again.voice.worker)

    def test_voice_mode_can_be_asked_for_while_the_models_load(self):
        self.voice.ready = self.voice.microphone = False
        self.worker.orders.clear()
        self.voice.converse(True)
        self.assertNotIn(("listen", True), self.worker.orders)
        self.voice._event("ready", 0.1)
        self.assertIn(("listen", True), self.worker.orders)

    def test_only_what_is_said_to_it_counts(self):
        with mock.patch.object(self.app, "enqueue") as asked:
            self.hear("We should delete the old project tomorrow.")
            self.hear("What time is it?")
            asked.assert_not_called()
            self.assertEqual(self.spoken(), [])
            self.hear("Argos, fix the tests.")
            asked.assert_called_once_with("fix the tests.", voice=True)
            self.hear("Explain this.", held=True)  # with the button there is no need for its name
            self.assertEqual(asked.call_count, 2)
            self.hear("Argos.")
            self.assertEqual(self.voice.turn(), "listening")
            self.hear("Now list the files.")
            self.assertEqual(asked.call_args.args, ("Now list the files.",))

    def test_the_noise_of_the_room_does_not_reach_the_windows(self):
        self.voice._event("level", "user", 0.1)
        self.assertEqual((self.voice.live()["turn"], self.voice.live()["level"]), ("waiting", 0.0))
        self.hear("Argos.")
        self.assertGreater(self.voice.live()["level"], 0)

    def test_the_process_reads_everything_only_while_it_matters(self):
        told = lambda: [order[1] for order in self.worker.orders if order[0] == "attend"]
        self.voice._event("level", "user", 0.1)
        self.assertEqual(told(), [False])
        self.hear("Argos.")  # it waits for the order, which comes without the name
        self.assertEqual(told(), [False, True])
        self.voice.awake_until = 0.0
        self.voice._event("level", "user", 0.1)
        self.assertEqual(told(), [False, True, False])
        self.voice.say("It is ready.")
        self.voice._event("level", "user", 0.1)
        self.assertEqual(told()[3:], [True])  # talking over it interrupts it

    def test_the_reply_is_read_aloud_without_code(self):
        self.model.openai("It **works**. See [the docs](http://x.test/a).\n```python\nprint(1)\n```\nBye for now.")
        self.hear("Argos, check it")
        until(lambda: "Bye for now." in self.spoken())
        until(lambda: not self.app.busy.locked())
        said = " ".join(self.spoken())
        self.assertIn("It works. See the docs.", said)
        self.assertNotIn("print", said)
        self.assertIn(self.voice.phrases.reply("finished"), said)
        self.finish_speaking()
        self.assertEqual(self.voice.turn(), "listening")  # the user can answer at once

    def test_typed_requests_are_answered_in_silence(self):
        self.model.openai("Quiet answer.")
        self.app.enqueue("hello")
        until(lambda: self.model.requests and not self.app.busy.locked())
        time.sleep(0.3)
        self.assertEqual(self.spoken(), [])

    def test_a_permission_needs_a_whole_spoken_yes(self):
        self.model.openai(calls=[("write_file", {"path": "a.txt", "content": "x"})])
        self.model.openai("Written.")
        self.hear("Argos, write it")
        until(lambda: self.voice.permission)
        self.assertEqual(self.voice.turn(), "asking")
        self.hear("Yes, I told him that yesterday.")
        self.hear("Maybe.")
        self.hear("Yes.")  # it is still asking: this is its own voice
        self.assertFalse((self.work / "a.txt").exists())
        self.assertTrue(self.voice.permission)
        self.finish_speaking()
        self.hear("Yes.")
        until(lambda: (self.work / "a.txt").exists())
        until(lambda: not self.app.busy.locked())

    def test_a_permission_can_be_refused_and_silence_is_not_a_yes(self):
        self.model.openai(calls=[("write_file", {"path": "a.txt", "content": "x"})])
        self.model.openai("Fine.")
        self.hear("Argos, write it")
        until(lambda: self.voice.permission)
        self.finish_speaking()
        self.hear("No.")
        until(lambda: not self.app.busy.locked())
        self.assertFalse((self.work / "a.txt").exists())
        self.finish_speaking()
        self.voice._confirm("Delete. Are you sure?", mock.Mock())
        self.voice.question[1] = 0
        until(lambda: self.voice.question is None)

    def test_voice_mode_waits_for_its_name_if_the_user_wants_it(self):
        self.voice.save({"follow_up": False})
        self.voice.converse(True)
        self.assertEqual(self.voice.turn(), "waiting")
        with mock.patch.object(self.app, "enqueue") as asked:
            self.hear("Explain this project to me.")
            asked.assert_not_called()
            self.hear("Argos, explain this project to me.")
            asked.assert_called_once_with("explain this project to me.", voice=True)
            self.voice.save({"wake": False})
            self.hear("Explain this project to me.")
            self.assertEqual(asked.call_count, 2)

    def test_talking_over_a_reply_silences_it_and_its_own_echo_does_not(self):
        self.voice.save({"wake": False})
        self.voice.converse(True)
        self.voice._say("The tests pass and I changed two files in the project.")
        self.voice._event("saying", *next(iter(self.voice.speaking.items())))
        self.voice._event("partial", "the test pass and I change two files")
        self.assertTrue(self.voice.speaking)
        self.voice._event("partial", "wait, look at something else")
        self.assertFalse(self.voice.speaking)
        self.model.openai("Sure.")
        self.hear("Wait, look at something else.")
        until(lambda: self.model.requests)
        self.assertIn("look at something else", str(self.model.requests[-1]))

    def test_an_order_silences_it_however_much_it_has_said(self):
        self.voice.converse(True)
        for sentence in ("I can open programs, look for files and write them.", "Argos also reads the screen and looks at the time.",
                         "It tells you what it finds in each folder.", "There is something else I should say about it."):
            self.voice._say(sentence)
        for number, text in list(self.voice.speaking.items()):
            self.voice._event("saying", number, text)
        for number in list(self.voice.speaking)[:2]:
            self.voice._event("said", number)
        for sentence in self.voice.spoken:
            sentence[0] -= 60  # they ended long ago
        self.voice._event("partial", "Look for the time at the screen")
        self.assertFalse(self.voice.speaking)
        # Its name is in what it is saying: nothing tells the order from the echo until the sentence ends
        self.voice._say("Argos can do it.")
        self.voice._event("saying", *next(iter(self.voice.speaking.items())))
        with mock.patch.object(self.app, "enqueue") as asked:
            self.hear("Argos, do the sum.")
            asked.assert_called_once()
        self.assertFalse(self.voice.speaking)

    def test_what_is_said_over_a_task_reaches_it_at_once_and_its_answer_is_read(self):
        self.app.busy.acquire()
        self.voice.save({"wake": False})
        self.voice.converse(True)
        self.hear("Do it in blue instead.")
        number, text, _ = self.app.agent.steering[0]
        self.assertEqual((text, self.app.queue), ("Do it in blue instead.", []))
        run = self.app.feed.begin(0)
        self.voice.muted.add(run)
        self.app.feed.put({"type": "text", "text": "The old reply goes on. "})
        self.app.feed.put({"type": "steered", "id": number, "text": text})
        self.app.feed.put({"type": "text", "text": "Now it is blue.\n"})
        until(lambda: "Now it is blue." in self.spoken())
        self.assertNotIn("The old reply goes on.", self.spoken())
        self.app.agent.steering.clear()
        self.app.busy.release()

    def test_the_rest_of_a_silenced_reply_is_not_read_and_the_next_one_is(self):
        self.model.openai("One. Two.")
        self.hear("Argos, count")
        until(lambda: self.voice.runs)
        self.voice.hush()
        until(lambda: not self.app.busy.locked())
        time.sleep(0.3)
        self.assertNotIn(self.voice.phrases.reply("done"), self.spoken())
        self.model.openai("Three.")
        self.hear("Argos, go on")
        until(lambda: "Three." in self.spoken())

    def test_voice_mode_needs_no_name_and_lasts_until_it_is_turned_off(self):
        self.voice.save({"wake": False})
        self.voice.converse(True)
        self.assertTrue(self.voice.microphone)
        self.assertEqual(self.voice.turn(), "listening")
        self.hear("Um.")
        for answer in ("First.", "Second."):
            self.model.openai(answer)
            self.hear("Explain this project to me.")
            until(lambda: answer in self.spoken())
            self.finish_speaking()
            until(lambda: not self.app.busy.locked())
        self.assertEqual(len(self.model.requests), 2)
        self.assertTrue(json.loads((self.config.home / "config.json").read_text(encoding="utf-8"))["voice"]["conversation"])
        self.hear("Go to sleep.")
        until(lambda: not self.voice.conversation)
        until(lambda: not self.voice.microphone)

    def test_stop_works_over_its_own_voice(self):
        self.voice.say("There are three folders and everything works.")
        number, text = next(iter(self.voice.speaking.items()))
        self.voice._event("saying", number, text)
        self.hear("There are three folders")  # its own echo
        self.assertTrue(self.voice.speaking)
        with mock.patch.object(self.app, "stop") as stop, mock.patch.object(self.app, "busy") as busy:
            busy.locked.return_value = True
            self.voice._event("speech", True)
            self.voice._event("partial", "There are three folders stop")
            stop.assert_called_once()
        self.assertIn(("hush",), self.worker.orders)

    def test_a_stop_mixed_with_its_own_words_counts_and_another_sentence_does_not(self):
        self.voice.say("It keeps telling things for quite a while.")
        number, text = next(iter(self.voice.speaking.items()))
        self.voice._event("saying", number, text)
        self.assertEqual(self.voice._interrupts("It keeps telling things and stop quite a while"), "stop")
        self.assertIsNone(self.voice._interrupts("It keeps telling things for quite"))
        self.assertIsNone(self.voice._interrupts("the bus stop near my old house"))

    def test_its_own_words_are_taken_off_the_start(self):
        self.voice.spoken.append([time.monotonic(), {"i", "could", "not", "do", "that"}, 0])
        with mock.patch.object(self.app, "enqueue") as asked:
            self.hear("I could not do that. Argos, try again with more memory.")
            asked.assert_called_once_with("try again with more memory.", voice=True)

    def test_stop_followed_by_more_words_while_it_works(self):
        with mock.patch.object(self.app, "stop") as stop, mock.patch.object(self.app, "busy") as busy:
            busy.locked.return_value = True
            self.hear("Stop, don't do that!")
            stop.assert_called_once()

    def test_commands_start_before_the_sentence_ends(self):
        done = []
        with mock.patch.object(instant.Instant, "_open", lambda s, v, say: done.append(v["name"])), \
                mock.patch.object(instant.Instant, "_type", lambda s, v, say: done.append(v["text"])):
            self.voice._event("speech", True)
            self.voice._event("partial", "Argos, open notepad and")
            self.voice._event("partial", "Argos, open notepad and type")
            self.assertEqual(done, [])
            self.voice._event("partial", "Argos, open notepad and type hello")
            until(lambda: done == ["notepad"])
            self.voice._event("heard", "Argos, open notepad and type hello world.", 0.0, None, False)
            until(lambda: len(done) == 2)
            self.assertEqual(done, ["notepad", "hello world"])  # not opened twice

    def test_orders_run_in_the_order_they_were_said(self):
        done = []

        def slow(values, say):
            time.sleep(0.2)
            done.append("open")

        self.voice.instant._open, self.voice.instant._type = slow, lambda values, say: done.append("type")
        self.hear("Argos, open notepad.")
        self.hear("Argos, type hello.")
        until(lambda: done == ["open", "type"])

    def test_risky_commands_never_start_early(self):
        with mock.patch.object(self.voice.instant, "run") as run:
            self.voice._event("speech", True)
            for _ in range(3):
                self.voice._event("partial", "Argos, press shift+delete and then go on")
            time.sleep(0.1)
            run.assert_not_called()

    def test_the_model_chooses_what_the_particles_look_like(self):
        box = self.app.agent.toolbox(32000)
        box.run("orb", {"form": "Galaxy", "color": "red"})
        live = self.voice.live()
        self.assertEqual((live["shape"], live["form"], live["tint"]), ("galaxy", "", "#ff4a4a"))
        box.run("orb", {"form": "\u2764", "color": "#00FF00", "seconds": 5})
        live = self.voice.live()
        self.assertEqual((live["shape"], live["form"], live["tint"]), ("", "\u2764", "#00ff00"))
        for wrong in ({"form": "far too long for this"}, {"color": "reddish"}):
            with self.assertRaises(ToolError):
                box.run("orb", wrong)
        box.run("orb", {"form": "auto"})
        self.assertEqual([self.voice.live()[k] for k in ("shape", "form", "tint")], ["", "", ""])
        self.hear("Argos, change the orb")
        until(lambda: self.model.requests)
        self.assertIn("orb", [tool["function"]["name"] for tool in self.model.requests[0][2]["tools"]])

    def test_the_model_animates_figures(self):
        box = self.app.agent.toolbox(32000)
        for name in figures.ANIMALS:
            for action in figures.ACTIONS:
                box.run("orb", {"form": name, "action": action})
                figure = self.voice.shape(self.voice.live()["form"])
                self.assertEqual(len(figure["points"]), figures.POINTS * 7)
                self.assertTrue(all(0 <= bone < len(figure["bones"]) for bone in figure["points"][::7]))
                self.assertTrue(all(bone[0] < n for n, bone in enumerate(figure["bones"])))
        parts = [{"name": "arm", "from": [0, 0, 0], "to": [0, 0.6, 0], "size": 0.1},
                 {"name": "hand", "from": [0, 0.6, 0], "to": [0.2, 0.8, 0], "on": "arm", "swing": 30, "turn": "z"}]
        box.run("orb", {"parts": parts, "speed": 2, "color": "green"})
        live = self.voice.live()
        figure = self.voice.shape(live["form"])
        self.assertEqual((len(figure["bones"]), figure["bones"][2][0], figure["speed"], live["tint"]), (3, 1, 2, "#4ade80"))
        self.assertLessEqual(len(self.voice.figures), 4)
        for wrong in ({"form": "dog", "action": "fly to the moon"}, {"parts": "no"}, {"parts": [{"from": [0, 0]}]},
                      {"parts": [{"from": [0, 0, 0], "to": [1, 0, "x"]}]}, {"parts": [{**parts[0], "on": "nothing"}]}, {"parts": parts * 2}):
            with self.assertRaises(ToolError):
                box.run("orb", wrong)

    def follow(self, *events):
        run = self.app.feed.begin(0)
        self.app.feed.put({"type": "user", "text": "x", "voice": True})
        for event in events:
            self.app.feed.put(event)
        until(lambda: self.voice.caught == (run, len(events) + 1))

    def test_the_voice_catches_up_with_the_actions(self):
        self.app.busy.acquire()
        self.follow({"type": "text", "text": "I looked at the folder. Opening the photo.\n"},
                    {"type": "message_end", "content": "", "calls": 1}, {"type": "tool", "id": "a", "name": "run_command"})
        self.assertEqual(list(self.voice.speaking.values()), ["I looked at the folder.", "Opening the photo."])
        self.assertNotIn("hurry", [order[0] for order in self.worker.orders])
        self.app.feed.put({"type": "tool_result", "id": "a"})  # the photo is open: the rest of it is old news
        until(lambda: ("hurry", 1) in self.worker.orders)
        self.assertIn(("skip", [2]), self.worker.orders)
        self.assertEqual(list(self.voice.speaking.values()), ["I looked at the folder."])
        self.app.feed.put({"type": "text", "text": "There it is. It was taken in May.\n"})
        self.app.feed.put({"type": "message_end", "content": "", "calls": 0})
        until(lambda: len(self.voice.speaking) == 3)  # the answer is said whole
        self.app.busy.release()

    def test_the_words_before_an_action_do_not_wait_for_its_order_to_be_written(self):
        self.app.busy.acquire()
        self.follow({"type": "text", "text": "Opening the photo."})
        self.assertEqual(self.spoken(), [])  # it may go on
        self.app.feed.put({"type": "call", "text": {"index": 0, "name": "run_command", "delta": "{"}})
        until(lambda: self.spoken() == ["Opening the photo."])
        self.app.busy.release()

    def test_what_tells_the_action_still_to_come_is_kept(self):
        self.app.busy.acquire()
        self.follow({"type": "text", "text": "Here I go now. First I open it. Then I cut it.\n"},
                    {"type": "message_end", "content": "", "calls": 2}, {"type": "tool", "id": "a", "name": "computer"},
                    {"type": "tool_result", "id": "a"})
        self.assertEqual(list(self.voice.speaking.values()), ["Here I go now.", "Then I cut it."])
        self.assertNotIn("hurry", [order[0] for order in self.worker.orders])
        self.app.busy.release()

    def test_each_drawing_appears_when_its_words_start_to_sound(self):
        drawn, ends = [], []
        steps = [("Look at this. It is the button.", lambda: drawn.append("circle")), ("And this.", lambda: drawn.append("arrow"))]
        self.assertFalse(self.voice.tell(steps, ends.append))  # nobody asked aloud: it is only shown
        self.app.busy.acquire()
        self.follow({"type": "text", "text": "I show it to you.\n"}, {"type": "message_end", "content": "", "calls": 1})
        self.assertTrue(self.voice.tell(steps, ends.append))
        self.assertEqual(self.spoken(), ["I show it to you.", "Look at this.", "It is the button.", "And this."])
        self.assertTrue(self.voice.telling())
        for number, seen in ((1, []), (2, ["circle"]), (3, ["circle"]), (4, ["circle", "arrow"])):
            self.voice._event("sounding", number)
            self.assertEqual(drawn, seen)
            self.voice._event("said", number)
        self.assertEqual(ends, [True])
        self.assertFalse(self.voice.telling())
        self.voice.tell(steps, ends.append)
        self.voice.hush()
        self.assertEqual((ends, self.voice.cues), ([True, False], {}))  # silenced: the drawings go too
        self.app.busy.release()

    def test_stop_counts_whoever_it_sounds_like_and_so_does_the_button(self):
        self.voice.settings["only_me"] = True
        self.voice._say("There are three folders and everything works.")
        self.hear("Wait, look at something else.", same=0.2)
        self.assertTrue(self.voice.speaking)
        self.hear("Stop.", same=0.2)
        self.assertFalse(self.voice.speaking)
        self.voice._say("There are three folders and everything works.")
        self.app.action("/api/voice/stop", {})
        self.assertFalse(self.voice.speaking)
        with mock.patch.object(self.app, "stop") as stop, mock.patch.object(self.app, "busy") as busy:
            busy.locked.return_value = True
            self.hear("Stop.", same=0.2)
            stop.assert_called_once()
            self.app.action("/api/voice/stop", {})
            self.assertEqual(stop.call_count, 2)

    def test_another_voice_is_ignored_when_it_knows_the_users(self):
        (self.config.home / "voice-print.json").write_text("[1.0]", encoding="utf-8")
        self.voice.save({"only_me": True})
        with mock.patch.object(self.app, "enqueue") as asked:
            self.hear("Argos, send it", same=0.3)
            asked.assert_not_called()
            self.hear("Argos, send it", same=0.9)
            asked.assert_called_once()
        self.voice.forget()
        with self.assertRaisesRegex(ValueError, "Teach it"):
            self.voice.save({"only_me": True})

    def test_the_button_listens_to_anyone_and_waits_for_a_long_sentence(self):
        (self.config.home / "voice-print.json").write_text("[1.0]", encoding="utf-8")
        self.voice.save({"only_me": True})
        with mock.patch.object(self.app, "enqueue") as asked:
            self.hear("Argos, check the tests", same=0.3)
            asked.assert_not_called()
            self.assertIn("did not sound like your voice", self.voice.live()["error"])
            self.voice.listen()
            self.voice._event("speech", True)
            self.voice.awake_until = time.monotonic() - 20  # it took longer to say than the time it waits
            self.assertEqual(self.voice.turn(), "listening")
            self.voice._event("heard", "Check the tests", 0.0, 0.3, False)
            self.voice._event("speech", False)
            asked.assert_called_once_with("Check the tests", voice=True)
            self.hear("Check them again", same=0.3)  # one tap, one sentence
            asked.assert_called_once()

    def test_a_slow_click_listens_and_a_second_tap_takes_it_back(self):
        self.voice.talk(True)
        self.voice.talk(False)
        self.voice._event("heard", "", 0.0, None, True)  # nothing was said while it was down
        self.assertEqual(self.voice.turn(), "listening")
        self.voice.listen()
        self.assertEqual(self.voice.turn(), "waiting")

    def test_reminders_are_set_by_voice_and_said_when_due(self):
        self.hear("Argos, remind me in 5 minutes to call Ana.")
        until(lambda: self.app.reminders.list())
        self.assertEqual(self.app.reminders.list()[0]["text"], "call Ana")
        self.app.reminders.add(1, "stretch")
        until(lambda: any("stretch" in s for s in self.spoken()))
        self.assertEqual(self.app.notices[-1]["text"], "stretch")
        self.assertEqual(len(json.loads((self.config.home / "reminders.json").read_text(encoding="utf-8"))), 1)

    def test_the_microphone_is_closed_when_nobody_needs_it(self):
        self.voice.save({"wake": False})
        until(lambda: not self.voice.microphone)
        self.voice.talk(True)
        self.assertTrue(self.voice.microphone)
        self.assertIn(("hold", True), self.worker.orders)
        self.voice.talk(False)
        self.hear("What time is it?", held=True)
        until(lambda: not self.voice.microphone)
        until(lambda: self.spoken())

    def test_dictation_types_everything_until_told_to_stop(self):
        with mock.patch("argos.control.keyboard") as keyboard:
            self.voice.dictate(True)
            self.hear("Dear Ana, I will be late.")
            until(lambda: keyboard.called)
            keyboard.assert_called_once_with("type", "Dear Ana, I will be late. ")
            self.hear("Stop.")
            self.assertFalse(self.voice.dictating)

    def test_settings_are_checked(self):
        self.voice.save({"voice": 99, "speed": 9, "speak": "shout", "language": "ES-es!", "shortcut": "ctrl+alt+j"})
        saved = self.config.data["voice"]
        self.assertEqual((saved["voice"], saved["speed"], saved["speak"], saved["language"], saved["shortcut"]),
                         (9, 1.8, "voice", "ese", "ctrl+alt+j"))
        with self.assertRaises(ValueError):
            self.voice.save({"shortcut": "j"})
        self.assertEqual(self.app.state()["voice"]["turn"], "waiting")
        with self.assertRaises(LookupError):
            self.app.action("/api/voice/nothing", {})


class Sentences(Base):
    def setUp(self):
        super().setUp()
        self.events, self.texts = [], iter(())
        self.sound = np.ones(BLOCK, np.float32) * 0.1
        self.listener = ears.Listener(lambda block: block.max() > 0, lambda samples: self.text,
                                      Phrases(self.config.home), lambda *e: self.events.append(e), wait=True)

    def feed(self, voice, seconds):
        for _ in range(round(seconds * RATE / BLOCK)):
            self.listener.feed(self.sound * voice)
            if any(e[0] == "heard" for e in self.events):
                return

    def silence_needed(self, text):
        self.text, self.events[:] = text, []
        self.feed(1, 1)
        for count in range(100):
            self.listener.feed(self.sound * 0)
            if any(e[0] == "heard" for e in self.events):
                return count * BLOCK / RATE
        self.fail("the sentence never ended")

    def test_a_command_ends_sooner_than_an_unfinished_sentence(self):
        self.assertLess(self.silence_needed("Next tab."), 0.4)
        self.assertLess(self.silence_needed("Explain the project."), 0.8)
        self.assertGreater(self.silence_needed("Explain the"), 1.1)

    def test_the_sound_from_before_the_voice_was_noticed_is_kept(self):
        self.text = "Next tab."
        self.feed(0, 1)
        self.feed(1, 0.5)
        self.feed(0, 1)
        heard = next(e for e in self.events if e[0] == "heard")
        self.assertGreater(len(heard[3]) / RATE, 0.9)

    def test_holding_the_button_ignores_pauses(self):
        self.text = "First. Second."
        self.listener.hold(True)
        self.feed(1, 0.5)
        self.feed(0, 3)
        self.feed(1, 0.5)
        self.assertFalse([e for e in self.events if e[0] == "heard"])
        self.listener.hold(False)
        self.assertEqual([e[1] for e in self.events if e[0] == "heard"], ["First. Second."])

    def read(self, text, attentive, seconds=20):
        """Seconds of sound the recognizer goes through while that is being said."""
        self.text, self.events[:], read = text, [], []
        self.listener.attentive = attentive
        self.listener.decode = lambda samples: read.append(len(samples) / RATE) or self.text
        self.feed(1, seconds)
        self.feed(0, 2)
        self.assertEqual([e[1] for e in self.events if e[0] == "heard"], [text])
        return sum(read)

    def test_what_is_not_for_argos_is_not_read_again_and_again(self):
        film = "I told you not to come back here"
        self.assertLess(self.read(film, False), 30)  # its beginning, and all of it once
        self.assertLess(self.read("", False), 50)  # music without words
        self.assertGreater(self.read(film, True), 100)
        self.assertGreater(self.read(f"Argos, {film}", False), 100)

    def test_the_voice_process_knows_when_everything_matters(self):
        ear = ears.Ears(self.config.home, self.config.home, lambda *e: None)
        ear.attend(False)  # before the models are loaded
        ear.listener = self.listener
        ear.attend(False)
        self.assertFalse(self.listener.attentive)

    def test_numbers_are_read_several_times(self):
        ear = ears.Ears(self.config.home, self.config.home, lambda *e: None)
        with mock.patch.object(ear, "decode_all", return_value=["in 20 minutes", "in 20 minutes", "in 2 minutes",
                                                                "in 20 minutes"]) as again:
            self.assertEqual(ear.certain(np.zeros(RATE, np.float32), "in 2 minutes"), "in 20 minutes")
            self.assertEqual(ear.certain(np.zeros(RATE, np.float32), "no figures"), "no figures")
            again.assert_called_once()


class Sounds(unittest.TestCase):
    def test_its_own_voice_is_taken_out_and_the_users_stays(self):
        rng = np.random.default_rng(0)
        count = RATE * 8
        shape = np.convolve(rng.normal(size=count), np.ones(6) / 6, "same")
        played = (shape * (0.1 + 0.1 * np.sin(np.arange(count) / 2500))).astype(np.float32)
        delay = RATE // 12
        heard = np.concatenate([np.zeros(delay), played])[:count].astype(np.float32) * 0.7
        user = np.zeros(count, np.float32)
        user[RATE * 6:RATE * 7] = 0.2 * np.sin(np.arange(RATE) * 0.3)
        now = [50.0]
        cancel, out = echo.Echo(lambda: now[0]), []
        for start in range(0, count - BLOCK, BLOCK):
            cancel.play(played[start:start + BLOCK], 50 + start / RATE)
            now[0] = 50 + (start + BLOCK) / RATE
            out.append(cancel.clean((heard + user)[start:start + BLOCK])[0])
        out = np.concatenate(out)

        def power(x):
            return float(np.mean(x ** 2))

        alone, both = slice(RATE * 4, RATE * 6), slice(RATE * 6, RATE * 7)
        self.assertLess(power(out[alone]), power(heard[alone]) / 30)
        self.assertLess(power(out[both] - user[both]), power(user[both]) / 5)

    def test_the_speaker_goes_faster_skips_and_survives(self):
        played, events = [], []

        class Stream:
            def __init__(self, kind, name, rate, samples, count):
                self.memory = [(sound.ctypes.c_int16 * samples)() for _ in range(count)]
                self.headers = [sound._Header() for _ in range(count)]

            def do(self, name, header=None):
                if name == "Write":
                    played.append(1)
                    header.flags |= 1

            def wait(self, milliseconds):
                pass

            def close(self):
                pass

        with mock.patch("argos.sound._Stream", Stream):
            speaker = sound.Speaker(lambda level: None, events.append, mock.Mock())
            tone = np.sin(np.arange(44100) * 0.03).astype(np.float32)

            def say(name, pace=1.0, skip=False):
                played.clear()
                one = sound.Sound(speaker.turn, tone, 44100, echo.resample(tone, 44100), lambda: events.append(f"{name} starts"))
                one.pace, one.skip = pace, skip
                speaker.queue.put(one)
                speaker.mark(lambda: events.append(f"{name} ends"))
                until(lambda: f"{name} ends" in events)
                return len(played)

            self.assertEqual(say("a"), 25)
            self.assertAlmostEqual(say("b", pace=1.35), 19, delta=1)
            self.assertEqual(say("c", skip=True), 0)
            speaker.queue.put(sound.Sound(speaker.turn, None, 44100, None, None))  # something that cannot be played
            self.assertEqual(say("d"), 25)
        self.assertEqual([e for e in events if "starts" in e], ["a starts", "b starts", "d starts"])

    def test_figures_are_said_in_words(self):
        say = aloud.Aloud({}).say
        for text, words in (
                ("It is 11:14, not 9:05 or 12:00.", "It is eleven fourteen, not nine oh five or twelve o'clock."),
                ("3.5 GB of 1,250 MB, 82%", "three point five gigabytes of one thousand two hundred fifty megabytes, eighty-two percent"),
                ("Version 0.13.0 on 2026-12-20.", "Version zero point thirteen point zero on December twenty, two thousand twenty-six."),
                ("180/180 tests, 1920x1080", "one hundred eighty of one hundred eighty tests, one thousand nine hundred twenty by one thousand eighty"),
                ("-5 \u00b0C, $1 and 1 h", "minus five degrees, one dollar and one hour"), ("MP3 and 2nd", "MP three and 2nd"),
                ("2,000,001", "two million one"), ("612345678", "six one two three four five six seven eight"),
                ("0.05", "zero point zero five"), ("No figures", "No figures")):
            self.assertEqual(say(text), words)
        # Another language: its own separators, words that agree with the next one and numbers with no rule
        table = {"decimal": ",", "decimals": 2, "agree": [["[a-z]*as", [["one$", "ona"]]]]}
        say = aloud.Aloud(table).say
        self.assertEqual(say("1.250 and 3,25 and 1 casas"), "one thousand two hundred fifty and three point twenty-five and ona casas")
        phrases = Phrases("no-such-folder")
        self.assertIsNone(aloud.table(phrases, "fr"))
        phrases.data = {"language": "fr", "aloud": table}
        self.assertEqual((aloud.table(phrases, "fr"), aloud.table(phrases, "en")), (table, {}))

    def test_hurried_speech_is_shorter_and_keeps_its_pitch(self):
        rate = 44100
        tone = np.sin(np.arange(rate * 2) * 2 * np.pi * 180 / rate).astype(np.float32) * 0.5
        fast = sound.stretch(tone, rate, 1.35)
        self.assertAlmostEqual(len(fast) / len(tone), 1 / 1.35, delta=0.03)
        spectrum = np.abs(np.fft.rfft(fast))
        self.assertAlmostEqual(spectrum.argmax() * rate / len(fast), 180, delta=2)
        self.assertLess(np.abs(np.diff(fast)).max(), 0.03)  # no clicks where the pieces meet
        self.assertIs(sound.stretch(tone, rate, 1.0), tone)

    def test_nothing_is_changed_while_it_is_silent(self):
        block = np.random.default_rng(1).normal(size=BLOCK).astype(np.float32)
        out, loud = echo.Echo().clean(block)
        np.testing.assert_array_equal(out, block)
        self.assertEqual(loud, 0.0)

    def test_the_orb_takes_the_shape_of_what_is_said(self):
        from argos import shapes

        for said, shape, read in (("\u23F0 It is time.", "\u23F0", "It is time."), ("It is 14:35 now.", "14:35", "It is 14:35 now."),
                                  ("Battery at 45 %.", "45%", "Battery at 45 %."), ("\U0001F44D\U0001F3FD Done", "\U0001F44D", "Done"),
                                  ("Version 3.5 is out", "", "Version 3.5 is out")):
            self.assertEqual((shapes.of(said), shapes.without_emoji(said)), (shape, read))
        self.assertEqual(voice.Reader().add("All done. \U0001F389\n"), ["All done. \U0001F389"])
        cloud = shapes.points("\u2764")
        if os.name == "nt":
            self.assertEqual(len(cloud), shapes.POINTS * 6)
        places = list(zip(*[iter(cloud)] * 6))
        self.assertTrue(all(abs(x) <= 1.31 and abs(y) <= 1.01 and abs(z) < 0.3 for x, y, z, *_ in places))
        self.assertTrue(all(abs(nx * nx + ny * ny + nz * nz - 1) < 0.01 for _, _, _, nx, ny, nz in places))

    def test_replies_are_cut_where_a_person_would_breathe(self):
        reader, out = voice.Reader(), []
        for piece in ("The file server.py has ver", "sion 3.5 now. And it", " works!\n- **One** thing\n| a | b |\n", "End"):
            out += reader.add(piece)
        out += reader.add("", end=True)
        self.assertEqual(out, ["The file server.py has version 3.5 now.", "And it works!", "One thing", "End"])
        self.assertTrue(reader.skipped)
        self.assertEqual(voice.plain("# See https://example.com/a/b?c=1 `x`"), "See example.com x")


class Commands(Base):
    def setUp(self):
        super().setUp()
        self.asked = []
        self.instant = instant.Instant(Phrases(self.config.home), lambda text, do: self.asked.append((text, do)) or text,
                                       mock.Mock(), mock.Mock())
        self.instant.apps.found = [("Notepad", "n"), ("Visual Studio Code", "c"), ("Visual Studio 2026", "v"), ("Word", "w")]

    def test_apps_are_found_by_part_of_their_name(self):
        find = self.instant.apps.find
        self.assertEqual(find("word")[1], "w")
        self.assertEqual(find("studio code")[1], "c")
        self.assertEqual(find("Notpad")[1], "n")
        self.assertIsNone(find("the project and fix it"))
        with self.assertRaises(instant.NotHere):
            self.instant.run("open", {"name": "the project and fix it"})

    def test_send_is_asked_unless_the_switch_is_off(self):
        send = [{"name": "Send", "type": "Button", "x": 1, "y": 2}]
        with mock.patch("argos.instant._control", return_value=send), mock.patch("argos.hands.perform") as press, \
                mock.patch("argos.uia.foreground", return_value=9), mock.patch("argos.windows.purpose", return_value="whatsapp") as where:
            self.instant.run("click", {"name": "send"})
            self.assertEqual((len(self.asked), press.call_count), (1, 0))
            self.instant.ask_sends = lambda: False
            self.instant.run("click", {"name": "send"})
            self.assertEqual((len(self.asked), press.call_count), (1, 1))
            where.return_value = "notepad"
            self.instant.run("click", {"name": "send"})
            self.assertEqual((len(self.asked), press.call_count), (2, 1))

    def test_nothing_is_typed_if_the_app_does_not_come_to_the_front(self):
        with mock.patch("argos.instant.subprocess.Popen"), mock.patch("argos.windows.listing", return_value=[]), \
                mock.patch("argos.windows.arrives", return_value=False) as arrives, \
                mock.patch("argos.control.keyboard") as keyboard:
            self.assertIn("has not come to the front", self.instant.run("open", {"name": "word"}))
            self.instant.run("type", {"text": "private"})
            self.instant.run("save", {})
            keyboard.assert_not_called()
            arrives.return_value, self.instant.lost = True, float("-inf")
            self.assertEqual(self.instant.run("open", {"name": "word"}), "Opening Word.")
            self.instant.run("type", {"text": "hello"})
            keyboard.assert_called_once()

    def test_a_risky_button_is_asked_about_and_two_alike_are_not_guessed(self):
        items = [{"name": n, "type": "Button", "x": 1, "y": 2} for n in ("Delete", "Save", "Open", "Open")]
        with mock.patch("argos.instant._control", side_effect=lambda name: [i for i in items if i["name"] == name]), \
                mock.patch("argos.hands.perform") as click:
            self.assertIn("Are you sure", self.instant.run("click", {"name": "Delete"}))
            click.assert_not_called()
            self.asked[0][1]()
            click.assert_called_once()
            self.instant.run("click", {"name": "Save"})
            self.assertEqual(click.call_count, 2)
            self.assertIn("2", self.instant.run("click", {"name": "Open"}))
            self.assertEqual(click.call_count, 2)

    def test_keys_that_close_or_delete_are_asked_about(self):
        with mock.patch("argos.control.keyboard") as keyboard:
            self.instant.run("press", {"name": "alt f4"})
            keyboard.assert_not_called()
            self.instant.run("press", {"name": "Control S"})
            keyboard.assert_called_once_with("key", "ctrl+s")

    def test_its_own_window_is_left_alone(self):
        with mock.patch("argos.control.keyboard", side_effect=ValueError("own")):
            self.assertEqual(self.instant.run("type", {"text": "yes"}), self.instant.phrases.reply("own_window"))


class SpeechModels(Base):
    def test_an_archive_is_unpacked_whole_and_never_outside(self):
        with mock.patch("argos.speech.folder", return_value=self.config.home / "speech"):
            download = speech.Download(self.config.home)
        download.folder.mkdir()
        name = "supertonic3.tar.bz2"

        def pack(path):
            with tarfile.open(download.folder / name, "w:bz2") as out:
                info = tarfile.TarInfo(path)
                info.size = 2
                out.addfile(info, io.BytesIO(b"ok"))

        pack("long-name/voice.bin")
        download._fetch(name)
        self.assertEqual((download.folder / "supertonic3" / "voice.bin").read_bytes(), b"ok")
        self.assertFalse((download.folder / name).exists())
        self.assertNotIn(name, download.missing())
        self.assertEqual(download.status()["done"], speech.FILES[name][0])
        pack("../../outside.txt")
        with self.assertRaises(tarfile.TarError):
            download._unpack(download.folder / name)
        self.assertFalse((self.config.home.parent / "outside.txt").exists())


class Guide(Base):
    def setUp(self):
        super().setUp()
        self.toolbox = Toolbox(self.work, self.config.home, self.skills, sees=True)
        self.toolbox.overlay = overlay.Overlay()
        self.sent = []
        self.toolbox.overlay._send = lambda *order: self.sent.append(order) or True

    def test_it_points_without_touching(self):
        with mock.patch("argos.screen.monitors", return_value=[(0, 0, 3840, 2160)]), \
                mock.patch("argos.hands.perform") as touched:
            self.toolbox.run("point", {"monitor": 1, "x": 100, "y": 50, "width": 40, "height": 10, "text": "Here"})
            touched.assert_not_called()
        self.assertEqual((self.sent[0][0], self.sent[0][1]["box"], self.sent[0][1]["text"], self.sent[0][1]["number"]),
                         ("mark", (160, 90, 80, 20), "Here", 1))  # around its middle, at twice the size
        item = {"name": "Save", "type": "Button", "x": 5, "y": 5, "box": (1, 2, 30, 10)}
        with mock.patch("argos.uia.foreground"), mock.patch("argos.uia.controls", return_value=[item]):
            self.toolbox.run("point", {"name": "save", "shape": "box"})
        self.assertEqual((self.sent[-1][1]["box"], self.sent[-1][1]["shape"], self.sent[-1][1]["number"]), ((1, 2, 30, 10), "box", 2))
        self.assertFalse(self.toolbox.needs_permission("point", {}))
        with self.assertRaises(ToolError):
            self.toolbox.run("point", {"text": "nowhere"})

    def test_an_explanation_goes_with_the_voice_or_with_the_eyes(self):
        steps = [{"say": "This button", "name": "Run"}, {"say": "starts this.", "shape": "arrow", "from": {"name": "Run"},
                                                        "x": 10, "y": 20, "width": 30, "height": 40, "color": "pink"},
                 {"shape": "draw", "points": [[1, 2], [30, 40]]}]
        run = {"name": "Run", "type": "Button", "x": 5, "y": 5, "box": (1, 2, 30, 10)}
        told = []

        class Narrator:
            def tell(self, steps, ended):
                told.append((steps, ended))
                return True

            def telling(self):
                return False

        self.toolbox.narrator = Narrator()
        with mock.patch("argos.screen.monitors", return_value=[(0, 0, 1920, 1080)]), \
                mock.patch("argos.uia.foreground"), mock.patch("argos.uia.controls", return_value=[run]):
            self.assertIn("do not repeat", self.toolbox.run("point", {"steps": steps})[0])
            (first, second), ended = told[0]
            self.assertEqual((first[0], self.sent), ("This button", []))  # nothing before its words sound
            first[1]()
            second[1]()
            marks = [order[1] for order in self.sent if order[0] == "mark"]
            self.assertEqual([m["shape"] for m in marks], ["circle", "arrow", "draw"])
            self.assertEqual((marks[1]["source"], marks[1]["box"], marks[1]["color"]), ((1, 2, 30, 10), (0, 0, 30, 40), (255, 92, 158)))  # its middle is near the corner: kept on the monitor
            ended(True)
            self.assertEqual(self.sent[-1], ("linger", overlay.LINGERS))
            count = len(self.sent)
            ended(False)  # silenced
            first[1]()
            self.assertEqual(len(self.sent), count)
            # Without voice each step has its words written, and they come at the pace of reading
            self.toolbox.narrator, self.sent[:] = None, []
            with mock.patch.object(guide, "READ", (0.01, 10000)):
                self.toolbox.run("point", {"steps": steps})
                until(lambda: len([o for o in self.sent if o[0] == "mark"]) == 3)
            self.assertEqual(next(o for o in self.sent if o[0] == "mark")[1]["text"], "This button")
            for wrong in ([{"say": "x", "x": 5}], [{"x": 1, "y": 1, "shape": "star"}], "steps", [{"points": [[1, 1]]}]):
                with self.assertRaises(ToolError):
                    self.toolbox.run("point", {"steps": wrong})

    def test_it_waits_for_the_click_of_the_user(self):
        where = {"x": 100, "y": 100, "width": 50, "height": 20, "wait": True}
        with mock.patch("argos.screen.monitors", return_value=[(0, 0, 1920, 1080)]), \
                mock.patch("argos.guide.control") as control, mock.patch("argos.screen.grab") as grab:
            control.real_point.return_value = (100, 100)
            control._user32.return_value.GetAsyncKeyState.side_effect = [0, 0x8000, 0, 0x8000]
            control._cursor.side_effect = [(5, 5), (120, 110)]  # the first click is somewhere else
            self.assertIn("The user clicked", self.toolbox.run("point", where)[0])
            grab.assert_not_called()  # seeing the screen has its own permission
            control._user32.return_value.GetAsyncKeyState.side_effect = None
            control._user32.return_value.GetAsyncKeyState.return_value = 0
            self.toolbox.called = lambda: True
            self.assertIn("said something else", self.toolbox.run("point", where)[0])
            with self.assertRaises(ToolError):
                self.toolbox.run("point", {"say": "Press it", "wait": True})

    def test_a_bare_point_takes_the_control_under_it(self):
        items = [{"name": n, "box": box} for n, box in (("All", (0, 0, 1900, 1000)), ("Bar", (90, 90, 300, 60)), ("Ok", (100, 100, 40, 20)))]
        with mock.patch("argos.screen.monitors", return_value=[(0, 0, 1920, 1080)]), \
                mock.patch("argos.guide._window_at"), mock.patch("argos.uia.controls", return_value=items):
            places = guide.Places()
            self.assertEqual(places.box({"x": 110, "y": 105}, 1), (100, 100, 40, 20))
            self.assertEqual(places.box({"x": 300, "y": 105}, 1), (90, 90, 300, 60))
            self.assertEqual(places.box({"x": 900, "y": 700}, 1), (886, 686, 28, 28))

    def test_the_user_chooses_whether_captures_show_the_drawings(self):
        drawn = self.toolbox.overlay
        with drawn.unseen():  # nothing drawn yet, and nothing to hide
            pass
        drawn.capture(True)
        self.assertEqual((drawn.captured, self.sent), (True, []))
        drawn.process, drawn.pipe = mock.Mock(), mock.Mock(**{"poll.side_effect": [False, True]})
        with drawn.unseen():  # the model never sees them
            self.assertEqual(self.sent, [("capture", False, True)])
        self.assertEqual(self.sent[-1], ("capture", True, False))
        drawn.capture(False)
        self.sent.clear()
        with drawn.unseen():
            self.assertEqual(self.sent, [])

    def test_the_ring_before_a_click_can_be_turned_off(self):
        self.toolbox._aim(5, 6)
        self.toolbox.rings = False
        self.toolbox._aim(7, 8)
        self.assertEqual(self.sent, [("target", 5, 6)])

    def test_drawings_have_the_size_of_what_they_surround(self):
        fonts, swarm = {"text": overlay._font(15)}, overlay.Swarm()
        for turn in overlay.COLORS:
            drawn = overlay.companion(swarm, turn, 0.5, "hello", 0.03, 1, fonts)
            self.assertEqual(drawn.size, (overlay.WIDTH, overlay.HEIGHT))
        box, monitor = (300, 300, 200, 40), (0, 0, 1920, 1080)
        for shape in sketch.SHAPES:
            mark = {"shape": shape, "box": box, "text": "Press", "number": 1, "path": [(300, 300), (400, 340), (500, 300)]}
            drawing = sketch.Drawing(mark, monitor, 1, fonts["text"], 10)
            half, whole = drawing.frame(10 + drawing.seconds / 4), drawing.frame(99)
            self.assertLess(np.count_nonzero(np.asarray(half)[:, :, 3]), np.count_nonzero(np.asarray(whole)[:, :, 3]))
            if shape in ("circle", "box", "arrow", "underline"):  # what it shows stays visible
                page = Image.new("L", (1920, 1080))
                page.paste(whole.getchannel("A"), (drawing.left, drawing.top))
                self.assertEqual(page.crop((310, 305, 490, 330)).getextrema(), (0, 0), shape)
        # At the edge of the screen it stays inside
        corner = sketch.Drawing({"shape": "circle", "box": (1900, 0, 20, 20), "text": "A long label here"}, monitor, 1, fonts["text"], 0)
        self.assertGreaterEqual(corner.top, 0)
        self.assertLessEqual(corner.left + corner.frame(99).width, 1920)

    def test_reminders_from_the_model(self):
        from argos.reminders import Reminders

        due = []
        self.toolbox.reminders = Reminders(self.config.home, due.append)
        self.addCleanup(self.toolbox.reminders.close)
        self.assertIn("set for", self.toolbox.run("remind", {"minutes": 30, "text": "stretch"})[0])
        listed = self.toolbox.run("remind", {"action": "list"})[0]
        self.toolbox.run("remind", {"action": "remove", "id": listed.split(":")[0]})
        self.assertIn("no reminders", self.toolbox.run("remind", {"action": "list"})[0])
        with self.assertRaises(ToolError):
            self.toolbox.run("remind", {"minutes": -4, "text": "x"})
        self.assertEqual(due, [])


if __name__ == "__main__":
    unittest.main()
