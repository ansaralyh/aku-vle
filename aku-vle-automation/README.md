# AKU VLE assistant

This program opens your own Aga Khan University VLE (Moodle) in Chrome and walks through the courses you are enrolled in. You log in yourself. The password is never written to a file.

It can play a video at normal speed, open PDFs and readings, and show quiz questions. It records an activity as complete only when Moodle's own completion status says so.

It will not:

- type or save your password
- bypass login, CAPTCHA, or a locked activity
- skip a video to the end or fake a completion tick
- choose a quiz answer for you
- submit a personal attestation
- create a certificate that Moodle has not released

## What was checked on the live site

The public login page at `https://vle.aku.edu/login/index.php` was opened. It is Moodle with the Boost theme. The form fields are `#username`, `#password`, and `#loginbtn`. The site loads Video.js, and the installed activity plugins include quiz and custom certificate. Course pages are only visible after login, so activity detection accepts both the classic topic list and the newer course cards. Run `python main.py inspect` after you log in. That saves the real course list to `data/inspect/snapshot.json`.

A login tried with the username and password from chat was rejected by Moodle (`Invalid login`). Those values were not saved. Log in by typing them into the Chrome window.

## One-time setup

Open Terminal in Cursor (`Terminal` → `New Terminal`) and run:

```bash
cd "/Users/ansarali/Desktop/untitled folder 2/aku-vle-automation"
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

Google Chrome is already installed on this Mac, and the program uses it. The bundled Chromium install is only a fallback.

## Log in

```bash
python main.py login
```

Chrome opens on the VLE login page. Type your username and password there. When the dashboard appears, come back to the terminal and press Enter. The session stays in `browser_profile/`, so the next run usually skips login.

If Moodle sends you back to the login page later, the program pauses and waits for you to log in again.

## Check that the computer can reach the site

```bash
python main.py check
```

This only opens the login form. It does not log in.

## See your courses

```bash
python main.py courses
```

```bash
python main.py inspect
```

`courses` saves names and links. `inspect` also saves every section and activity it can see, without opening them.

## Run one course first

```bash
python main.py run --course "part of the course name"
```

The program prints the course name and waits. Press Enter to start it, type `skip` to leave it, or type `stop` to end.

What you will see:

- A video plays at normal speed until the player reaches the end. The program then checks Moodle. If Moodle still shows "not complete" and there is a Mark as done button, it asks you to type `YES` before clicking that button.
- A PDF or reading is opened. Text that can be extracted is saved for your own reference. Mark as done is clicked only after you type `YES`.
- A quiz shows the question, the options, and any related passage already saved from a reading. You type the option number. Type `START` before an attempt is opened. Type `NEXT` or `FINISH` before those buttons are clicked. An attestation is never clicked.
- An assignment, forum, attendance item, or checklist is shown to you and left for you to complete.

Then look at the report:

```bash
python main.py status
python main.py report
```

Reports are text files in `data/reports/`.

## Run everything

Set this in `config.yaml` if you do not want the question before each course:

```yaml
confirm_each_course: false
```

Then:

```bash
python main.py run
```

## Commands

| Command | What it does |
|---|---|
| `python main.py login` | Open Chrome and wait while you log in |
| `python main.py check` | Confirm the login form loads |
| `python main.py courses` | Save the course list |
| `python main.py inspect` | Save courses and their activities |
| `python main.py run` | Process pending activities |
| `python main.py run --course "Name"` | Process one course |
| `python main.py pause` | Pause after the current step (use a second terminal) |
| `python main.py resume` | Continue a paused run |
| `python main.py stop` | Stop after the current step |
| `python main.py status` | Show the dashboard |
| `python main.py report` | Write a text report for each course |
| `python main.py retry-failed` | Try activities that failed |
| `python main.py run --include-needs-user` | Also reopen items waiting for you |
| `python main.py open --course "Name"` | Open a course and leave it on screen |
| `python main.py reset` | Delete saved progress after you type `RESET` |

Pause, resume, and stop are safe to run in a second terminal while `run` is working. Progress is stored in `data/progress.db` after every activity. Closing the computer and starting `python main.py run` again continues from that record. A video that was interrupted starts from the beginning, because the program does not skip ahead.

`reset` does not log you out. To forget the browser session, quit Chrome and delete the `browser_profile` folder.

## Settings

Edit `config.yaml` only. The useful ones:

- `headless` must stay `false` so you can log in.
- `confirm_each_course` asks before each course.
- `max_video_hours` is the longest a single video is allowed to play before the program gives up and records the problem.
- `max_pdf_mb` skips text extraction for very large files. The file is still opened.

## Logs

`logs/automation.log` records each course, activity, video progress, and error.

## If something goes wrong

- **Invalid login:** Moodle rejected the username or password. AKU usernames are the part before `@` in an AKU email. Type them into the Chrome window. The program cannot fix a rejected password.
- **Chrome profile is already open:** close the Chrome window this project opened, then run the command again.
- **No activities detected:** run `python main.py inspect` and look at `data/inspect/snapshot.json`. The raw page is also saved to `data/inspect/unexpected-course.html` when a course page has no detectable activities.
- **A video never finishes:** the player may be blocked or embedded in a frame the browser cannot read. The activity is saved as waiting for you. Finish it in Chrome, then run `python main.py run --include-needs-user --course "Name"`.
