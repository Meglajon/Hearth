# Hearth

![Hearth](hearth/icon.png)

Home life, kept in one place: a personal desktop toolbox. One window, a sidebar of tools, and each tool is a
self-contained "sub-app" you can add to over time. It ships with these:

| Tool | What it does |
|---|---|
| **Photos** | Very fast photo and video browser with a timestamp "power filter" for clearing out work photos, plus finding and naming the people in your photos, video playback, duplicate finding and photo-book folders. |
| **Mail** | A simple Gmail client - read, write, reply, forward, archive - that also sorts email into categories and pulls out your latest insurance documents, subscriptions and regular bills. |
| **3D printing** | Opens Workbench, which prepares designs for a Tronxy XY-2 Pro printer and fills its SD card, and keeps a library of every part so that it can be printed again. |
| **My apps** | Opens your games, programs and web pages, and keeps them up to date, from one place. |

Everything runs on this computer. Nothing is uploaded anywhere.

## Setting up (once)

**Windows:** double-click **Install Hearth.bat**. It creates a private Python
environment in this folder, downloads the libraries (about 180 MB), runs a
self-test, and puts a **Hearth** shortcut on the Desktop.

**Mac / Linux:** `sh install_mac_linux.sh`, then `.venv/bin/python -m hearth`.

Needs Python 3.10 or newer (3.12 is the safest choice).

Hearth fits laptop screens: when there isn't room, the rows of buttons wrap onto a
second line instead of running off the edge, and long folder names are shortened with
"…" (hover over them to see the whole name).

If setup stops, it says at which step and why, and shows the end of its log. Everything
it did is kept in `install_log.txt` (and the download details in `install_pip_log.txt`)
in the Hearth folder: send those to get help. Running the installer again is always safe;
it repairs a damaged setup.

If Hearth doesn't open after installing, double-click **Start Hearth - show errors.bat**:
it starts Hearth in a window that shows what went wrong.

To keep Hearth on the taskbar, open it, right-click its button there and choose **Pin to
taskbar**. If you pinned it before version 1.12.1, open this version once, unpin the old
one and pin it again: from then on it stays, with Hearth's icon. Hearth puts itself in the
Start menu too.

Hearth's logo is a round, ember-coloured badge with a fireplace. If the Desktop shortcut
still shows the old square one after updating, Windows is showing a saved copy: it
catches up after a restart.

## Updating

Hearth looks for a new version on GitHub when it opens and every few hours. When there is
one, the button at the bottom of the sidebar turns blue: **Update to 1.13.0**. Click it to
see what's new, then **Update now**. Hearth fetches it, restarts, and leaves your settings,
photos, mail and parts library alone. **Check for updates** looks straight away.

* It works with a copy from GitHub Desktop or from **Download ZIP**.
* If Hearth's own files have been changed on this computer it stops and says so, rather
  than overwriting them.
* Checking only reads Hearth's public GitHub page. Nothing about this computer is sent.

## Photos

### Clearing out work photos

1. **Open folder…** and pick the library (e.g. `Desktop\2026`). The first scan reads
   each photo's details; after that the folder opens instantly.
2. Click **My working pattern…** once: set your hours and working days, and add
   any holidays/days off. Photos taken on days off are never treated as work photos.
3. *(Optional, but it makes the filter much more precise.)* In the filters, under
   **Work and places → Where**, click
   **Find my workplace from my photos** - it looks for the spot where your
   working-hours photos were taken on the most different days and asks you to
   confirm it (or select a photo taken at work and click **Use selected photo**).
   Then choose **Where → Taken at work**.
4. Click **Work hours**. The grid now shows only photos taken in working hours on
   working days, skipping UK bank holidays and your days off.
5. Review. **Ctrl+A** then **X** marks everything shown as *Reject*; click any
   personal photo and press **U** to un-mark it.
6. **Delete rejected…** moves them to the Recycle Bin. Nothing is deleted before
   this step, and nothing is ever deleted permanently by Hearth.

A different phone (e.g. your wife's, who doesn't work standard hours) shows up
under **Camera / phone** - untick it and the filter ignores those photos.

### Videos

Videos show a frame from the video as their thumbnail. Select one and it is ready to
play in the details panel on the right; open it in the big viewer (Space or
double-click) and it plays straight away, with Space to pause. **O** still opens it
in your usual player.

### Turning and straightening photos

**R** / **L**, the **⟲ ⟳** buttons on the bottom bar, **Rotate left / right** under the
preview on the right, or right-click turns the selected photos a quarter turn left or right.
The picture turns on screen straight away, even on a slow external drive.
For phone and camera photos this is lossless: only the "which way up" note in the
file changes, so nothing is lost and turning back restores the file exactly.

**S** (or **Straighten…** in the big viewer) opens a window to straighten a tilted
photo by a small angle against a grid. The bright frame shows what will be kept.
The photo is saved again at high quality with its date, camera and location; the
original goes to the Recycle Bin first, so it can always be restored.

### Photo montages (e.g. calendar pages)

**Montage…** (bottom bar, or Tools ▾) makes print-ready montages from the photos shown
in the browser, or from the photos you've selected. Filter first: for example
**Evenings & weekends**, **Hide copies**, **Hide repeats** and **At least 2 MP**.

* **Calendar**: a cover for the year plus one page per month (13 images), each month
  using photos taken in that month. Or 12 month pages only, one page for a whole
  year, or one page from whatever you've chosen.
* **Year → All years**: each month's page uses that month's photos from every year
  (every January on the January page, and so on), shared out evenly between the years so
  a busy year doesn't take over. With 12 years, 12 photos per page gives one from each.
* Set the most photos per page; a month with fewer good photos uses fewer, bigger ones.
  Go up to hundreds for a mosaic of tiny photos (a spacing of about 0.5 mm suits).
* Previews are drawn quickly from the saved thumbnails; **Save** then reads every
  original photo so the printed pages are full quality.
* Photos are spread across different days and copies are left out. Only one photo is
  used from each moment: shots taken within a few seconds of each other always count as
  one moment, and so do similar shots of the same scene within two minutes.
* Photos you've marked Keep (K) are used first and tend to get the big spaces.
  **Shuffle** picks again and rearranges.
* **Click a photo in the big preview** to take it off the page; another photo takes its
  place if there is one. **Put back** undoes it.
* Pages: A4 or A3, landscape or portrait, or 30 cm square; layout in rows of whole
  photos, an even grid, or a **collage** (the default): mixed sizes, every photo
  keeping its own shape. Spacing, border, background and an optional month title.
* Saved as high-resolution JPEGs at 300 dpi (A4 is 3508 x 2480 pixels), named
  "2026-01 January.jpg" and so on.

### Photo mosaics

Choose **Photo mosaic** under **Make** to recreate one photo out of all the others: every
other photo shown in the browser becomes a tiny tile, placed where its colours match.

* The photo to recreate is the one you last clicked in the browser; **Choose…** picks another.
* **Photos across** sets how fine it is (70 across on A4 is about 4 mm per photo).
* **Original showing through** blends a little of the photo over the tiles so it shows
  more clearly from a distance; 0 % uses only your photos.
* A photo is never used right next to itself, and repeats are spread out. Click a tile
  in the preview to stop using that photo; **Shuffle** rearranges.
* Space between photos of 0 mm looks best. Saved at 300 dpi like the other montages.

### Filtering tips

* The filter panel has everything for narrowing down the photos, in this order: **Search
  file names…** and **Clear all**, **Year**, **People**, **What** (type, marks, photo
  book, shape, quality, blur, repeats), **When**, **Work and places** (Work hours,
  Evenings & weekends, your working pattern and where photos were taken) and
  **Camera / phone**. **Filters** above the photos shows or hides it.
* **Year** near the top of the filter panel shows one year at a time: pick it from the list,
  or click in the box, type the year (**2019**, or just **19**) and press **Enter**. Step
  with **− 1** / **+ 1** (years with no photos are skipped). Choose **All years**, or type
  **all**, to go back to everything.
* Unticking **Between dates** puts the dates back to the whole library, so nothing is
  left over from an earlier year or range.

* While any filter is on, a bar above the photos says what's filtered and how many are
  shown, with its own **Clear all filters** button. Clearing also puts the dates back to
  the whole library.
* Just change a date (or time) to filter by it: the "Between dates" box ticks itself.
* If the window ever freezes for more than a few seconds, Hearth writes what it was doing
  into `%APPDATA%\Hearth\hearth.log`, so it can be tracked down.

### More filters

**Shape** (landscape/portrait/square), **Quality** (at least 2, 5 or 8 megapixels),
**Hide possibly blurry**, **Hide copies** (one of each: edited "~2" versions, "(1)" and
"- Copy" files, identical re-saves) and **Hide repeats** (the best shot of each moment: bursts seconds apart, or retakes
of the same scene within two minutes).

### Large folders and backup drives

The first time a folder is opened, every photo is read once and a thumbnail is made.
Most phone photos carry a small preview inside the file, and Hearth uses that rather
than reading the whole photo, so even a USB hard drive fills in quickly; photos
without one take longer. Both are kept, so the next time only new or
changed files are read. A photo that has already been seen somewhere else (the same
file name and size, e.g. your Desktop photos copied onto a backup) is recognised and
not read again, and shares its thumbnail. You can keep browsing while it works: the
grid stays where you are and keeps your selection as new photos arrive.

### Browsing without the drive plugged in

After a folder has been read, Hearth saves a small preview of every photo on the
laptop, in the background. A blue bar above the photos counts them off (*"Saving
previews so you can browse without the drive: 12,300 of 62,074 done"*), and the
bottom line says *"Previews saved"* when they're all ready. You can carry on working
meanwhile. If you close Hearth or unplug the drive part way, nothing is lost: it
carries on from where it stopped next time the drive is plugged in. Then you can
unplug the drive and carry on:

* Open the folder as usual (Hearth reopens the last one by itself, and **Recent** marks
  it *drive not plugged in*). A blue bar says you're looking at saved previews.
* Flick through, filter, mark Keep / Reject, and press **C** to add photos to a photo
  book. They get the blue **B** straight away, but nothing is copied yet.
* Plug the drive back in. Hearth notices within a few seconds and the blue bar offers
  **Collect now**: press it and the photos you picked are copied into their photo books
  at full size. (Pressing **C** on them again does the same.) If Windows gives the drive
  a different letter this time (E: instead of F:), Hearth finds it there by itself - the
  bottom line says *"Found your photos on drive E:"* - and your marks, photo books and
  people come with it.
* Anything that needs the photo itself (rotating, straightening, deleting, moving,
  montages, opening in another program, playing videos) asks you to plug the drive in.

The previews are small (400 pixels across), good for choosing but a little soft in the
big viewer. They're kept on the laptop, about 1.5 GB for 60,000 photos.

If some photos have no preview yet, the blue bar says how many when the drive is
unplugged; leave Hearth open with the drive plugged in to finish them.

### Your marks are safe

Keep / Reject marks, photo-book photos (including ones waiting to be collected) and
the names of people are never thrown away behind your back:

* **A drive that's slow to wake up.** If Hearth can't read a folder for a moment, its
  photos stay as they were, and the bottom line suggests a **Rescan** in a minute.
* **A new drive letter, or a renamed or moved folder.** Hearth recognises the photos
  (same name and size, and gone from where they were) and their marks, photo books and
  people go with them. The bottom line says how many it recognised.
* **A photo moved away and put back** gets its mark back.
* **Only deleting through Hearth** (**Delete rejected…**) forgets a photo.
* **Daily backups.** Each day you open Photos, Hearth saves a copy of your marks and
  photo books (the last 14 days are kept) and, once a week, of the people you've named.
  **Tools ▾ → Bring back marks and photo books from a backup…** puts back anything that
  went missing, without undoing what you've done since.

### People: finding and naming who's in your photos

Hearth can find the faces in your photos, put the ones that look like the same person
together, and let you say who they are. Then the **People** box in the filters shows
only the photos of the people you tick.

1. Press **People** (above the photos), then **Look for people**. Hearth looks through
   the open folder in the background while you carry on. It reads every photo, so the
   drive needs to be plugged in. For 60,000 photos expect one to three hours,
   depending on the laptop and the drive. Press **Pause** to stop; it picks up where it left
   off, and once switched on it carries on by itself whenever you open a folder. Each
   photo is saved as soon as it's done, so pausing, closing Hearth or unplugging the
   drive loses nothing: when it carries on, the % on the **People** button starts from
   where it got to, not from 0.
2. On the left, **Unnamed - who are they?** lists piles of faces that look alike,
   biggest first. Click one, type who it is (e.g. *Mum*) and press **Enter**. If a few
   faces in the pile are someone else, select those first and type their name instead.
3. Hearth then finds that person in the rest of your photos by itself. Click their name
   to see its guesses under **To check**:
   * **Y** (or *✓ That's right*) when it's right,
   * type who it really is and press **Enter** when it's someone else,
   * **N** (*Not them*) when you don't know who it is.

   Select some faces (Ctrl+click, Shift+click, Ctrl+A) to act on just those; with
   nothing selected, the buttons act on every face shown. Each correction makes the
   next guesses better.
4. **Delete** (*Ignore*) puts away faces you don't want to name: strangers, posters,
   statues. **Seen once** holds faces that don't look like any other.
5. **Rename…** changes a name; renaming someone to a name that's already used joins
   the two. **Forget this name…** puts their faces back in the unnamed piles.

In the filters, tick one or more people. Type a few letters in **Type a name…** to
find someone (*jan*, *barn* or *j b* all find Janis Barnes) and press **Enter** to tick
them. The list can be sorted by **Most photos**, **First name A–Z** or **Surname A–Z**.
With **Only photos with all of them together** ticked, every ticked person must be in
the photo; otherwise any of them will do. **Invert** shows the photos they're *not* in.

#### Saying who's in a photo without leaving the photos

Click a photo: **People in this photo**, at the top of the details panel on the right,
shows each face Hearth found with a name box beside it.

* Type who it is and press **Enter**. Hearth's guesses are in blue italics: **✓** (or
  **Enter**) if it's right, or type who it really is. **✕** says it isn't them.
* **Add someone Hearth didn't find…** is for people it missed (turned away, far off, in
  a hat): type their name and press **Enter**. With several photos selected, the name
  goes on all of them. They're listed with 👤; **✕** takes them off again.

Names added this way count everywhere: in the People filter, the totals beside each name
and **Only photos with all of them together**. They're kept with the rest of the faces
and names, so nothing you've named before is touched.

The People window remembers where you put it and how wide you made its columns, and the
photo beside the faces stays the same size whatever its shape.

#### Saving the names into the photos themselves

**Save names into the photos…** in the People window writes who's in each photo into
the photo file, so Windows and other photo programs can see the names too. In Windows
Explorer they show as **Tags** (right-click a photo, Properties, Details), and programs
such as digiKam read the face boxes as well.

* Only names you've given or checked are saved: Hearth's guesses (blue italics) aren't,
  until you tick them. People you added by hand are saved without a box.
* JPEGs keep the names inside them. Only the names part changes: the picture itself,
  the date, the camera and the location are copied across byte for byte, and the
  photo's date modified stays the same. Other files (HEIC, PNG, videos) get a small
  file beside them with the same name plus `.xmp` (e.g. `IMG_0001.HEIC.xmp`).
* Each photo is checked before it's replaced: the new file is written next to it, read
  back from the drive, and only used if the picture is identical and the names read
  back correctly. Otherwise the photo is left exactly as it was and the summary says why.
* Press it again after naming more people: only photos whose names changed are written
  again, and names you've renamed or taken off are put right.
* **Take them out of … photos…** (in the same box) removes Hearth's names again. Keywords
  and face tags from other programs are never removed, and a name another program had
  already written stays.

The drive with the photos needs to be plugged in. Hearth keeps a list of every photo it
has saved names into (in `faces.sqlite`), so it can find them again even after you
delete all face data; each one is also noted in `hearth.log`.

Hearth only puts a name on a face by itself when it's fairly sure, so expect it to
miss some faces (side-on, small, blurry, sunglasses) rather than name strangers. Babies
and children change a lot as they grow: name a few photos from each age.

Everything happens on this computer: the faces and names are kept in `faces.sqlite` in
Hearth's folder, nothing is uploaded, and **Delete all face data…** in the People
window removes the lot (your photos aren't touched). Moving or deleting photos with
Hearth keeps their names in step. If the People button says an extra part is needed,
close Hearth and run **Install Hearth.bat** again.

Faces are found with two small, freely licensed models from the OpenCV project (YuNet,
MIT licence, and SFace, Apache 2.0 licence), kept with their licences in
`hearth/apps/photos/models`.

### The power filter

All the boxes combine (AND): dates, days of the week, time of day, bank holidays,
days off, location, type (photos / videos / screenshots / WhatsApp), mark, camera,
"possibly blurry", and **Invert** to flip the whole thing.

How each file is dated, most reliable first: camera timestamp (EXIF), video
timestamp, date in the file name, file modified date. A `*` after the date under a
thumbnail means only the file date was available. **Only trust camera timestamps**
keeps those out of time-based filters, and a photo whose time of day is unknown
never matches a time filter.

### Keys

| Key | Does |
|---|---|
| X / Delete | mark Reject |
| K / P | mark Keep |
| U | clear mark |
| C | copy to the current photo book |
| R / L | rotate right / left |
| S | straighten… |
| Space / Enter / double-click | big viewer (← → to move, Esc to return) |
| O | open in the default app |
| Ctrl + wheel, Ctrl + / Ctrl - | thumbnail size |
| Space (in the viewer, on a video) | play / pause |
| Ctrl+A, Shift+click, Ctrl+click | select |

### Photo books

**New ▾ → New photo book…** creates a folder. Select photos and press **C** (or
**Copy selected → book**) to *copy* them there; originals stay put. Copies are named
by date taken so they sort in order in photo-book software. A blue **B** badge marks
photos already in the current book, and **Book → Not in this photo book** hides them.
Photos added while their drive is unplugged wait until you press **Collect now** (see
*Browsing without the drive plugged in*). Copies are always the full-size original,
never the preview.

The details panel says where a photo stands: *copied at full size as …*, or *waiting*
and what it's waiting for. If you move or rename a photo book's folder, the book is
listed as *(folder not found)* and **C** says so; choose **New ▾ → Find this book's
folder…** and pick where it is now, and the photos in it and waiting for it come along.
(A book on a drive that came back under a new letter is found by itself.) Copies you
delete from the book's folder in Explorer are copied again next time you press **C**.

### Also in Tools ▾

* **Find identical copies** - byte-for-byte duplicates; one click rejects the spares.
* **Find similar shots** - bursts and retakes taken moments apart, sharpest first.
* **Select everything from the same day**.

## Mail

### Connecting (once)

**Connect to Gmail…** (top left; it says **Account…** once you're connected) - enter
your address and a Gmail *app password*. The dialog explains how to create one; it
takes two minutes. You can also give **Your name** (what people see when you write to
them) and a **Signature** added to the bottom of each new email.

Hearth then downloads your email for the period you choose. After that it checks for
new email by itself every five minutes while it's open (or click **Sync now**).

### Reading

* **Inbox**, **Starred**, **Sent**, **Drafts** and **All mail** are at the top of the
  list on the left. Unread emails are in **bold**; ★ marks starred ones.
* Click an email and it opens below the list. It's marked as read after a moment, in
  Gmail too. Links open in your web browser; an email address link starts a new email.
* **Save attachments…** saves them into a tidy folder (Documents\Hearth\category\sender).

### Writing

* **✏ New email** (or **Ctrl+N**). Type a name or address in **To** - it suggests people
  you've had email from. **Cc / Bcc** shows the extra boxes.
* **Attach files…**, or drag files onto the window. Gmail's limit is 25 MB in all.
* **Send (Ctrl+Enter)**. Nothing is lost if it fails: the email stays open and is kept
  in **Drafts**.
* Drafts save themselves as you type, and when you close the window. **Save draft
  (Ctrl+S)** does it now; **Discard…** throws the email away.
* **Reply**, **Reply all** and **Forward** quote the original (forwarding brings its
  attachments along).

### Tidying

* **Archive** takes an email out of the Inbox (it stays in All mail).
* **Delete** moves it to Gmail's Bin, which empties itself after 30 days. Hearth never
  deletes email for good.
* **Mark unread** and **Star** do what they say. Select several emails to do many at once.
* Made a mistake? **Ctrl+Z** undoes the last archive, delete, read mark or star.
* Changes go to Gmail straight away, so your phone and the Gmail website agree.

### Freeing up space

Google gives one allowance to Gmail, Google Photos and Drive together. **🧹 Free up
space…** (bottom left in Mail) helps you clear it.

* **Email** - pick **Emails with photos**, **Emails with videos**, **Big emails** or
  **Marketing over a year old** and click **Find**. It searches your whole mailbox, not
  just the period Hearth downloads, and lists the biggest first.
  * **Save attachments…** saves the photos and other files in the selected emails to a
    folder. Do this first for anything you want to keep.
  * **Move to Bin…** moves the selected emails to Gmail's Bin, after asking. The whole
    email goes, not just its photos. The space comes back when the Bin is emptied: by
    itself after 30 days, or straight away with **Open Gmail's Bin**.
* **Google Photos** - Google doesn't let other programs delete from Google Photos, so
  Hearth opens the right pages and gives the steps, starting with getting a copy.
  Deleting there can also delete photos from your phone.
* **Google Drive** - opens Drive's list of files, biggest first. Hearth's app password
  can't open Drive itself.

### Keys (in the email list)

| Key | Does |
|---|---|
| R / A / F | Reply / Reply all / Forward |
| E | Archive |
| Delete | Move to the Bin |
| U | Mark read or unread |
| S | Star or unstar |
| N or Ctrl+N | New email |
| Enter | Move into the email to scroll it (on a draft: carry on writing) |
| Ctrl+Z | Undo |

### Sorting

1. Besides your mail, Hearth reads the opening text of insurance, subscription and
   bill emails so it can find amounts and renewal dates.
2. Use the list on the left:
   * **Insurance documents** - the latest document email from each insurer, with
     attachments one click away.
   * **Subscriptions** - what you appear to be paying for regularly, how often, the
     last amount, and an estimated yearly total. Includes services it doesn't know
     by name but which send receipts on a regular beat.
   * **Regular bills**, **With attachments**, and a category for everything else
     (Church, School, Travel, Car, Health, Tax, Shopping…).
3. Teach it: right-click an email → **Always file this sender under…**, or
   **Categories ▾** to add your own category or extra keywords. Everything already
   downloaded is re-filed immediately.

Amounts and renewal dates are read from email text, so treat them as pointers to
check, not as exact figures.

## 3D printing

**Open Workbench** starts the 3D printer program in its own window. It comes with Hearth,
so there is nothing else to install except the free
[PrusaSlicer](https://www.prusa3d.com/prusaslicer/), which turns a design into a print file.

* **Parts library**: every part you put on the SD card or save is kept, with its picture,
  design, settings, dates printed, whether it came out well, and your notes.
* **Print again** opens Workbench with that part's print file ready for the SD card.
  **Open** loads its design, to change the size or settings; the new settings are kept as
  another version of the same part.
* Two parts come with it: the Celtic heart, and a stand that lets you work a 2024 Mac mini's
  power button by pressing down on the Mac
  ([gijsmans' design](https://www.thingiverse.com/thing:6826809), CC BY-SA).
* **Find designs** opens Thingiverse, Printables or MakerWorld in a window of its own, looking
  for whatever you typed. Press the site's own Download button and the design goes straight into
  the parts library, with its picture and a link back to its page. **Get ready to print** then
  opens it in Workbench. If a download has several pieces, you tick the ones to keep. Ready-made
  print files are turned away, because they were made for other people's printers.
* The first time, Find designs fetches a web browser part (about 125 MB). Sign in to a site
  there if it asks: Hearth keeps you signed in, and doesn't read or save the password. Google won't allow
  its own sign-in button inside other programs, so use an email address and password.
  Printables and MakerWorld may insist on checking that you're a person, and not let you past in
  this window. If so, press **Open in my browser**, download there, and drop the file on Workbench.
* The library is ordinary files in `Documents\Tronxy Workbench\Library`, so it can be
  backed up. Removing a part moves it to a `Removed` folder there.
* Closing Hearth doesn't close Workbench. Closing Workbench's window does.

## My apps

All your games, apps and programs in one place, in groups, each with a card to open it.

* **Your own web apps and games** come from the list on your GitHub home page
  (`meglajon.github.io`), with the same names, pictures and groups. Add one there and it
  turns up here by itself.
* **Open** gives each web app a window of its own, using your usual browser so that saved
  games are still there. (Firefox can't do that, so it uses a tab.) The **⋯** menu can open
  it in a browser tab, or open the copy on this computer.
* **Updates**: web apps are always the newest version. Copies kept in `Documents\GitHub` by
  GitHub Desktop can fall behind: Hearth checks them when you open My apps, and **Update
  all** (or **Update** on a card) brings them up to date. A copy with changes of your own in
  it is never overwritten. **Check for updates** looks straight away, for Hearth itself too.
* **Add ▾** finds programs in `Documents\GitHub`, or adds any program or web page.
* The **⋯** menu also renames a card or takes it off the list. That never touches the app
  itself, and **Add ▾ → Put back the ones I took off** undoes it.

## Adding your own tool

Coding rules for this repository (for people and AI agents) are in **AGENTS.md**.

Copy `hearth/apps/_template`, rename the folder, edit the few lines at the top,
and restart. Give it a picture by adding an `icon.png` (`python -m hearth.make_icons`
draws Hearth's own icons; add yours to it to match the style). It appears in the sidebar. Each tool gets its own settings and data
folder, and a crash in one tool doesn't stop the others. The template file explains
the rest.

```
hearth/
  app.py            the shell: window, sidebar, loads the tools
  core/             shared plumbing (settings, paths, theme, layout, the SubApp contract)
  apps/
    home/           front page
    photos/         meta.py filters.py dupes.py ops.py   <- logic, no GUI, unit-tested
                    grid.py panels.py viewer.py thumbs.py view.py  <- screens
    mail/           classify.py rules.py imap_client.py smtp_client.py sync.py store.py
                    compose.py drafts.py reading.py storage.py   <- logic, no GUI, unit-tested
                    view.py view_client.py compose_window.py mailbox.py
                    storage_window.py  <- screens
    _template/      starting point for a new tool
tests/              run with:  .venv\Scripts\python -m pytest tests
```

Drop-down lists, date/time boxes and sliders ignore the mouse wheel until you click
into them, so scrolling a panel never changes a setting by accident.

## Where things are kept

* Settings, the photo catalogue, thumbnails, the faces and names found in your photos,
  downloaded email, your email drafts and the log:
  `%APPDATA%\Hearth` (Windows) or `~/Library/Application Support/Hearth` (Mac).
  Deleting that folder resets Hearth; your photos and email are not in it.
* Daily backups of your marks, photo books and named people: the `photos\backups`
  folder inside it.
* The Gmail app password: Windows Credential Manager (only if you tick "Remember").
* **Run self-test.bat** re-checks the program against a built-in fake library and
  mailbox, and writes a report and screenshots to `selftest_output`.
