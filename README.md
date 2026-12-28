# Forward for Home Assistant

Connects [Forward](https://movemeforward.com) to your Home Assistant. Forward can then see and control what you exposed to Assist, and nothing else.

## Add it

You need to be an administrator of your Home Assistant, on version 2026.10 or later.

1. Under **Settings → Marketplace**, choose **Add from link**, enter `jamescobalt/forward-home-assistant` and add it. Home Assistant asks you to connect a GitHub account for this. Then open **Forward** in the list and install it. On Home Assistant 2026.10, add it to HACS as a custom repository in the same way.
2. Restart Home Assistant if it asks you to. After an update, always restart it.
3. Under **Settings → Devices & services**, choose **Add integration**, then **Forward**. It shows a code, good for ten minutes and good once.
4. In Forward, open **Settings → Integrations → Home Assistant**, choose your Home Assistant, and type the code.

### A version still being tried

A pre-release goes with a version of Forward that is not out yet. To get one, open **Forward** in the Marketplace and choose **Install another version** from its three dots menu.

## What it does

- It makes an account in Home Assistant named **Forward**, so what Forward does is told apart from what you do. It is an administrator's account.
- It tells Forward the names, rooms and states of what is exposed to Assist (**Settings → Voice assistants → Expose**), and changes as they happen. Anything you do not expose, Forward is not told of.
- It tells Forward the names of the people in your home, so you can say which is you. It does not say where anyone is. It also tells the names of your rooms.
- It shows the parts of your day you choose in Forward, under **Settings → Automations → Shown in Home Assistant**: what is under way, Today's Tasks and your Daily Habits as to-do lists you can tick, and what is coming. Nothing is shown until you choose it. These are not exposed to Assist unless you expose them.
- It says words from Forward on a speaker or voice device you exposed to Assist, in the voice you set up in Home Assistant. You choose which Nudges are said, and where, in Forward under **Settings → Automations**. If that voice is an online service, Home Assistant sends the words to it. Music on a speaker that cannot play an announcement over it is never stopped, and no sound file of the words is kept.
- It adds **Coach** to the assistants you can choose under **Settings → Voice assistants**, as the conversation agent. What is said on a voice device then goes to Forward's Coach, which does and says there only what you allow in Forward. Leave **Prefer handling commands locally** on, and Home Assistant still does simple commands itself. When Forward cannot be reached, Home Assistant's own assistant answers.
- It adds actions that have Forward start or end a Focus Session, take a break, start a guided meditation, start a Routine, finish or add a Task, check off a Daily Habit, or tell you something.
- Forward connects to Home Assistant. Home Assistant never calls Forward, and nothing passes through a server of Forward's.

Removing the integration removes its account, and so does **Disconnect** in Forward.

## Working on it

`custom_components/forward/messages.json` describes every message that passes. Forward holds a copy, and both sides' tests check what they send and read against it. A change there raises its `version`; `reads_from` is the oldest version still understood.

```
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
.venv/bin/ruff check .
```

## Licence

Mozilla Public License 2.0. See [LICENSE](LICENSE).
