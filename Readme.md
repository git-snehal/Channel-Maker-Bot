# 🎬 Channel Creator bot

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.8%2B-blue.svg" alt="Python Version">
  <img src="https://img.shields.io/badge/Telethon-Asyncio-orange.svg" alt="Framework">
  <img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License">
  <img src="https://img.shields.io/badge/Telegram-Userbot-informational.svg" alt="Telegram">
</p>

A Telegram userbot that turns an anime list into ready-to-use channels. It runs on your own Telegram account.

For each title in your list, the bot:

1. Creates a channel and its invite link
2. Adds your admins and bots
3. Gets the bot link from your link bot
4. Adds the channel to your Telegram folder
5. Posts the info card and your sticker
6. Sets the channel picture

Then it sends you a report with all the links.

> **⚠️ Admin rights:** the bot gives everyone you name as an admin full rights, including the right to add other admins. Only name accounts and bots you trust.

> **ℹ️ Private/Public:** the bot asks for this, but every channel is currently created as private.

---

## 🛠️ Setup

### 1. Get your keys

- **Telegram (required):** open [my.telegram.org](https://my.telegram.org), go to **API development tools** and create an app to get your `api_id` and `api_hash`.
- **TMDB (optional, for channel pictures):** get a free key from [TMDB's API settings](https://www.themoviedb.org/settings/api). Without it, the bot uses the picture from the info card.

### 2. Install

```bash
git clone https://github.com/git-snehal/Channel-Maker-Bot.git
cd Channel-Maker-Bot
pip install -r requirements.txt
```

### 3. Fill in `.env`

Git tracks `.env`, so first tell it to ignore your changes. Otherwise your keys could be uploaded with your next commit:

```bash
git update-index --skip-worktree .env
```

| Setting | What it is |
|---|---|
| `API_ID`, `API_HASH` | Your Telegram keys |
| `OWNER_ID` | Your numeric Telegram ID. Leave it blank for the first run |
| `TARGET_GROUP` | ID or @username of the group where the search bot answers `/a <title>`. Blank means no info cards |
| `TMDB_API_KEY` | Your TMDB key (optional) |
| `SESSION_NAME` | Name of the login file |
| `MIN_DELAY`, `MAX_DELAY` | Seconds to wait between channels |
| `COOLDOWN_EVERY` | Take a longer break after this many channels |
| `COOLDOWN_MIN`, `COOLDOWN_MAX` | Length of that break, in seconds |

### 4. Log in and set your ID

```bash
python Bot.py
```

Enter your phone number, the login code and your 2FA password if you have one. The bot then prints a line like `Logged in as ... (id=123456789)`.

Stop it, put that number in `OWNER_ID`, and start it again. **The bot ignores every command until `OWNER_ID` is set.**

To keep it running on a Linux VPS, start it inside `tmux`.

---

## ☁️ Run in Google Colab

The bot is kept in your Google Drive, so your login and progress survive when Colab disconnects.

**1. Add your keys.** Open the 🔑 **Secrets** panel on the left in Colab. Add `API_ID`, `API_HASH`, `TARGET_GROUP` and `TMDB_API_KEY`, and turn on notebook access for each one. Don't type keys into the notebook itself.

**2. Install.** Run this cell each time you open Colab:

```python
from google.colab import drive
drive.mount('/content/drive')

import os
if not os.path.exists('/content/drive/MyDrive/Channel-Maker-Bot'):
    !git clone https://github.com/git-snehal/Channel-Maker-Bot.git /content/drive/MyDrive/Channel-Maker-Bot
%cd /content/drive/MyDrive/Channel-Maker-Bot
!pip install -q -r requirements.txt
```

**3. Load your keys:**

```python
import os
from google.colab import userdata

for name in ['API_ID', 'API_HASH', 'OWNER_ID', 'TARGET_GROUP', 'TMDB_API_KEY']:
    try:
        os.environ[name] = userdata.get(name).strip()
        print(name, 'loaded')
    except Exception:
        print(name, 'is missing, or notebook access is off')
```

**4. Start the bot:**

```python
!python -u Bot.py
```

The first time, log in and copy the `id=` number it prints. Stop the cell, add the number as an `OWNER_ID` secret, then run steps 3 and 4 again.

**Good to know**

- Keep the Colab tab open. Colab stops when it's idle or reaches its time limit, so it isn't suited to running the bot 24/7.
- If it stops during a batch, run steps 2 to 4 again and send `/resume`.
- Run the bot in only one place at a time.
- To get a newer version of the bot, run `!git pull` after step 2.
- **Never share the `Channel-Maker-Bot` folder in your Drive.** Its `.session` file gives full access to your Telegram account.

---

## 📱 Usage

1. **Set a sticker (optional):** reply to a sticker with `/setsticker`.
2. **Create a Telegram folder (optional)** with at least one chat in it. Telegram doesn't allow empty folders.
3. **Send `/makechannel`**, for example in Saved Messages, and answer in the same chat:
   - Private or public
   - Admin usernames, separated by spaces, or `none`
   - Which of those admins is the link bot, or `none`
   - The folder name, or `none`
   - Your anime list
4. **Check the list** the bot sends back. You can send more titles to add them.
5. **Send `start`.** No channel is created before this.

Try 2 titles first before running a long list.

### List formats

All of these work, and you can send a long list in several messages.

**Plain:**

```
Monday
Black Clover
Cyberpunk

Tuesday
Jujutsu Kaisen
```

**Bullets with dates** (the dates and headings are left out):

```
❄️ Winter 2027 ANIME LIST ❄️

❄️ Monday

• Red Riding Hood: A Detective Story - 11/01/2027
• SAKAMOTO DAYS Season 2 - 18/01/2027
```

**Boxed schedule** (bold letters and split titles are fine):

```
╔ 𝗠𝗢𝗡𝗗𝗔𝗬
━━━━━━━━━━━━━━━━━━━━━━
🌸 4 January, 2027
╭─────────────────────────────
│ ❯ 𝗜𝗿𝘂𝗺𝗮-𝗸𝘂𝗻: 𝗜𝗿𝘂𝗠𝗮𝗳𝗶𝗮
│ 𝗘𝗱𝗶𝘁𝗶𝗼𝗻 ❞
│ ⏰ 7:30 PM
╰─────────────────────────────
```

### Sample report

```
🔗 Monday
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• Black Clover
Bot link: https://t.me/YourLinkBot?start=xxxx
/add_anime Clover, Black Clover, -1001234567890
Invite: https://t.me/+xxxxxxxx
🛡 Admins: @YourLinkBot, @AnotherBot
🖼 Pfp: TMDB (Black Clover)

✅ Completed: 1/1
📤 Info cards posted: 1, stickers posted: 1
🖼 Pfps set: 1
📁 Added to folder 'Winter 2027': 1
```

If the link bot doesn't send a link, the report shows the `/add_channel` command so you can send it yourself.

---

## 🎛️ Commands

| Command | What it does |
|---|---|
| `/makechannel` | Start a new batch |
| `/addadmin @user1 @user2` | Add admins to existing channels. Send the channels' @usernames or links next, then `start` |
| `/setsticker` | Reply to a sticker to save it as the default |
| `/setfolder <name>` | Change the folder for the current batch |
| `/status` | Show progress |
| `/resume` | Continue a stopped batch, or retry only the steps that failed |
| `/report` | Show the report for the current or last batch |
| `/cancel` | Stop the batch after the channel it's working on |

---

## 🛡️ Limits and safety

- **Telegram rate limits:** if Telegram asks the bot to wait, it pauses and tells you when to send `/resume`. If this happens often, raise `MIN_DELAY` and `MAX_DELAY`.
- **No duplicates:** progress is saved after every step, so `/resume` continues with the same channel.
- **Full folders:** a folder holds about 100 chats, or 200 with Telegram Premium. When it's full, use `/setfolder`, then `/resume` at the end to add the channels that missed out.
- **Your account:** creating many channels quickly can get an account limited. Use an established account and keep the delays.
- **Keep private:** never share or upload your filled-in `.env` or any `*.session` file.

## 📁 Files

```
├── Bot.py              # The bot
├── .env                # Settings template
├── requirements.txt    # Python packages
├── state.json          # Batch progress (created by the bot)
├── default_sticker.webp  # Saved sticker (created by the bot)
└── *.session           # Your Telegram login (created by the bot)
```
