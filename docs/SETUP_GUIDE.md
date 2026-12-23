# SupportBot setup guide: from new organization to live bot

9 December 2026

## Before you start

Any institution (a hospital, school, clinic, government office, shop) gets a working bot in nine steps, all done in the admin panel with no code: create the organization, add a model key, create the bot, give it knowledge, describe its data, define what it can do, test, publish, then run it day to day.

**You need:**

- The stack running (`docker compose up -d`) and the admin panel open at `http://localhost:8080` (or your server's address).
- A **super admin** login (created at first start from `SUPERADMIN_EMAIL` / `SUPERADMIN_PASSWORD` in `.env`). Only a super admin can create organizations.
- A **Gemini API key** from Google AI Studio for the bot's answers and document search.
- The institution's material: a brochure or FAQ (PDF, Word, Excel, text), its website address, and lists such as departments, staff, courses or services in Excel/CSV.

**Key ideas:**

| Term | What it is | Example |
| --- | --- | --- |
| Organization | One institution. Its bots, data, users and secrets are fully separated from every other organization. The bot introduces itself with the organization's name. | Loyola School |
| Bot | A chat assistant with a name, personality and settings. An organization can have several. | Vidya, Admissions Desk |
| Knowledge base | Documents, web pages and Q&A pairs the bot answers questions from, with citations. | Prospectus PDF, fee FAQ |
| List or form (entity) | Structured data with fields you define, on **Lists & forms**. A *list* is information the bot reads; a *form* is what it collects from visitors. | Course and Teacher (lists), Campus visit (form) |
| Entry (record) | One row of a list or form. | "Class 6, fee 45,000" |
| Bot action | Something the bot can do with a form: book, check status, cancel, register. | Book a campus visit |
| Reference number (token) | The number a bot action gives the visitor. | `VIS-20261210-004` |
| Channel | Where visitors chat: website widget, full-page link, WhatsApp. | School website |
| Draft and published version | You edit a draft; visitors only see what you publish. | v3 is live |

**Roles inside an organization** (each user can have a different role in each organization):

| Role | Can do |
| --- | --- |
| Org admin | Everything in the organization: members, secrets, data sources, retention, plus all below |
| Editor | Build bots: settings, knowledge, lists & forms, entries, bot actions, publish |
| Operator | Answer visitors in *Conversations* (take over a chat from the bot) |
| Viewer | Read-only: analytics, records, settings |

A **super admin** sits above all organizations: creates them and sets each one's monthly token budget.

## Step 1: Create the organization and its users

The organization's **Name** is what the bot says to visitors ("the assistant for *Loyola School*"), so type it exactly as the institution writes it, with capitals.

1. Sign in as the super admin and open **Organizations & users**.
2. Under *New organization* fill in:
    - **Name**: `Loyola School`
    - **Slug**: `loyola-school` (lowercase letters, digits and dashes; used internally, cannot clash with another organization)
3. Click **Create**, then pick the new organization in the selector at the top left. Everything you do next happens inside the selected organization.
4. In the **Members** card add each person with **Email**, **Full name** and **Role**. For a new person a **temporary password** appears once: copy it and send it to them privately. They change it under *My account* after signing in.
5. In the **Data retention and cost budget** card (optional):
    - *Delete conversations after*: for example `180` days. Bookings and other records are kept.
    - *Monthly LLM token budget*: set by the super admin, for example `5000000`. When it runs out the bot replies with its fallback message until next month.

A practical team for one institution: 1 org admin (the IT person), 1 or 2 editors (who build and update the bot), and front-desk staff as operators.

## Step 2: Add the AI model key

Each organization stores its own model key as an encrypted **secret**; the bot refers to it by name, and nobody can read the value back after saving.

1. Open **Secrets** (org admin).
2. Fill in:
    - **Name**: `gemini-key` (any name; you pick it in the bot later)
    - **Kind**: *LLM API key*
    - **Value**: paste the Gemini key
3. Click **Save**. The list shows the name only.

Other kinds you may need later: *Webhook secret* (signs notifications sent to another system), *DB password* and *API token* (for external data sources and WhatsApp).

If the server's `.env` has `GEMINI_API_KEY`, bots with no secret selected use that shared platform key instead. A separate key per organization keeps each institution's usage and billing apart.

## Step 3: Create the bot and fill in its settings

Start from a template when one fits (hospital, school, government office): it brings ready-made entities, actions, sample records and prompts that you then adjust. For any other kind of institution, create a blank bot and build steps 4 to 6 yourself.

**From a template:** open **Bot builder** (or **Templates**), choose *Start from a template*, pick e.g. *School*, give a **Name** (`Vidya - Admissions Desk`) and **Slug** (`admissions`), keep *sample data* on to get example records, and create.

**Blank:** **Bot builder** → **Create bot** with a Name and Slug.

The slug becomes part of the chat address (`/c/admissions`), so keep it short and lowercase. Then open the bot and go through its sections:

| Section | Field | What to put | Example |
| --- | --- | --- | --- |
| Identity | Name | Shown in the chat header | Vidya - Admissions Desk |
| Identity | Avatar URL | Optional image link | `https://loyola.edu.in/logo.png` |
| Identity | Persona | Who the bot is; `{{org_name}}` becomes the organization name | You are Vidya, the friendly admissions assistant of {{org_name}}. |
| Identity | Tone | How it speaks | friendly, respectful and concise |
| Conversation | Greeting (English / हिंदी) | First message in each language | Hello! I can tell you about classes and fees or book a campus visit. |
| Conversation | Quick replies | One per line; buttons under the greeting | Fees, Book a visit, Admission process |
| Conversation | Languages | Which languages it replies in; *auto* follows the visitor (English, Hindi, Hinglish) | en, hi, auto |
| Conversation | Fallback message | Shown when the model fails or the budget is used up | Sorry, please call the office at 0612-1234567. |
| Conversation | Disclaimer | Added to every prompt | Fees are subject to change; the office confirms admission. |
| Conversation | Timezone | For dates such as "tomorrow" | Asia/Kolkata |
| System prompt | Prompt | The job, what to use for what, and what never to do (see below) | |
| Language model | Provider / Model | Gemini, `gemini-2.5-flash` | |
| Language model | API key secret | The secret from step 2 | gemini-key |
| Language model | Temperature / Max tokens | 0.2 keeps answers factual; 1024 is enough | 0.2 / 1024 |
| Knowledge retrieval | Embedding provider, model, key secret | Gemini, `gemini-embedding-001`, gemini-key | |
| Knowledge retrieval | Top K / Min score | How many passages it reads, how close they must match; defaults 5 / 0.35 work | |
| Human handoff | Enabled, Business hours, Contact | Lets the bot pass the chat to staff | Mon to Sat 9 to 4, "call 0612-1234567" |

**A good system prompt** names the job, says where each kind of answer comes from, gives the order of questions for bookings, and sets limits:

```
Help parents with classes, fees, admission process and school timings, and book campus visits or register admission enquiries.
For classes and fees use list_class and list_fee_structure. For rules, dates and procedures use the documents.
When booking a visit, ask for the parent's name and the child's class together, then the 10-digit mobile number, then the date.
Never promise a seat or a discount; say the admission office decides.
```

Platform rules are always added on top: answer only from documents and data, never invent prices or dates, confirm before saving, keep replies short. Click **Save draft** after editing; nothing reaches visitors until you **Publish** (step 8).

## Step 4: Give the bot knowledge

The bot answers free questions (timings, rules, procedures, prices written in documents) only from what you add here, and cites the source as [1], [2]. If nothing matches, it says it doesn't know instead of guessing.

Open **Knowledge base**, check the bot selector at the top right, then add any mix of:

| Source | How | Good for | Example |
| --- | --- | --- | --- |
| File | Drag and drop. PDF, Word (DOCX), Excel (XLSX), CSV, TXT, Markdown, up to 20 MB. Images (PNG, JPG, WebP) and scanned PDFs are read by Gemini OCR. | Brochures, prospectus, rule books, fee sheets | `loyola-prospectus-2027.pdf` |
| URL | **Add URL** with a public web page | Pages that already explain things | `https://loyola.edu.in/admissions` |
| Q&A pair | A question and its exact answer | Short facts asked often, or corrections | Q: What are the school timings? A: 7:45 am to 1:30 pm, Monday to Saturday. |

Each source shows a status. Wait for **ready** (usually a few seconds); **failed** shows the reason, such as a scanned PDF with no Gemini key. Click a source to preview its chunks, or **re-index** it after changing retrieval settings.

**Test before chatting:** type a real question in the test search (e.g. `admission documents required`) and click **Search**. The top results should be the right passages. If not, add a Q&A pair with the exact wording parents use.

Tips:

- Put prices, dates and lists that change often in **entities** (step 5) instead of documents, so staff can update one row.
- One topic per Q&A pair; write the answer as you want it said.
- Remove outdated files instead of adding a newer one beside them, or the bot may quote both.
- After adding the bot's first knowledge, **publish** again so the live version knows it has documents.

## Step 5: Describe the institution's data (lists and forms)

The bot needs two kinds of data, both set up on **Lists & forms**:

- **Lists** hold information you keep up to date and the bot answers from exactly: classes, fees, doctors, departments, services.
- **Forms** hold what the bot collects from visitors and saves with a reference number: visit bookings, appointments, enquiries, complaints.

Think of each one as an Excel sheet: the fields are its columns, the entries its rows.

**Plan them on paper first.** For a school:

| Name | Kind | Main fields |
| --- | --- | --- |
| Class | List | Name, Seats, Age from, Age to |
| Fee structure | List | Class (link to Class), Admission fee, Annual fee |
| Visit booking | Form | Reference number, Parent name, Mobile number, Class (link to Class), Visit date, Time slot, Status |
| Admission enquiry | Form | Reference number, Parent name, Mobile number, Child name, Class, Status |

**Create a list or form:** open **Lists & forms** → **+ New list or form**, then:

1. **What is it?** Click *A list the bot reads* or *A form the bot fills in*.
2. **Name**: one item, e.g. *Visit booking*. Add a short description if you like.
3. **Starting fields**: tick the ones you need.
   - A form always gets a *Reference number* and a *Status* (Booked, Cancelled, Done). It also suggests Full name, Mobile number and Date: the mobile number is set up as an Indian 10-digit number and marked private, and the date runs from today to 30 days ahead.
   - If you already have lists, tick the ones each entry should link to (e.g. *Class*). The bot then asks which one.
4. Click **Create**. The bot permissions are set for you; you can change them later with the three tick boxes at the top.

**Add or change fields:** click **+ Add field** (or **Edit** on a row):

- Type the **field name** (e.g. *Visit date*). The **question the bot asks** is suggested (*Which visit date?*) and shown as a preview; change it if you want.
- Pick the **kind of information**:

| Kind | Use for | Settings offered |
| --- | --- | --- |
| Short text / Paragraph | Names, notes | Longest allowed |
| Mobile number / Email | Contact details | "Indian 10-digit mobile"; marked private automatically |
| Whole number / Amount | Seats, age, fees | Smallest and largest allowed |
| Date / Time / Date and time | Visits, slots | Earliest (any, today, tomorrow) and latest (7 to 90 days ahead, or another date) |
| Choice list | Status, time slot, working days | Options separated by commas; "visitor may pick several" |
| Yes / No | Active, paid | |
| Link to another list | A visit's class, an appointment's doctor | Which list |
| Reference number | The number a bot action gives | Format is set in the action |
| File | An attached document | |

- **The bot must ask for this** makes it compulsory. **Private information** hides it in exports and logs.
- *More options* has a Hindi name, the internal key, an exact pattern (regular expression) and *Hide from the bot* for staff-only fields.

**Add the entries:** open **Data browser**, pick the list, then either add rows by hand or **Import** a CSV/Excel file. Columns are matched to fields by name; **Check (dry run)** shows errors before anything is saved. A link column can hold the other entry's name or code (e.g. `Class 6`). **CSV** / **XLSX** export the list; *CSV with PII* is for org admins and is audited.

The bot always reads lists live, so a fee change in the Data browser applies to the next question with no publish. Adding or changing lists, forms and fields does need a publish.

## Step 6: Say what the bot can do (bot actions)

A bot action lets the bot work with a form: save it, check it, cancel it. The bot only collects the details; the server checks every rule, shows the visitor a summary, and saves only after they tap **Confirm**. A double tap never creates two bookings.

Open **Bot actions** → **+ New bot action**:

1. **What should the bot do?** Pick one:

| Choice | Does | Typical use |
| --- | --- | --- |
| Book or register | Collects details, checks your rules, saves the form and gives a reference number | Book a visit, register a complaint |
| Check status | The visitor gives their reference number and mobile number; the bot tells them the status | "Is VIS-20261210-004 confirmed?" |
| Cancel or change status | The visitor cancels their own entry, checked the same way | "Cancel my visit" |
| Check availability | Runs the rules without saving | "Is Saturday free?" |
| Read from another system | Looks something up in a database or API connected under **Data sources** | Exam results, order status |

2. **With which form?** Pick it, e.g. *Visit booking*, and click **Create**.

The action opens with ready-made settings and a sentence saying **when the bot should use it**. The bot reads that sentence to choose the action, so keep it specific: *"Book a campus visit for a parent on a date and time slot. Use when the user wants to visit or see the school."*

**Book or register settings.** Each block can be ticked on or off:

| Block | What you choose |
| --- | --- |
| 1. Details the bot collects | Tick fields in the order they are asked. For a link, choose how the entry is found (by name or code). |
| 2. Only on open days | Tick the open days (Mon to Sat), or take them from the linked entry (e.g. *Department → Working days*). Write the message for a closed day. |
| 3. Limit how many | E.g. at most 5 per *Visit date*, also per *Time slot*, counting only *Booked* entries. The limit can be a fixed number or come from the linked entry (e.g. *Dentist → Daily capacity*). |
| 4. Stop double bookings | E.g. the same *Mobile number* and *Visit date* with status *Booked*. |
| Give a reference number | Type fixed letters (`VIS-`) and add parts with the buttons (*Visit date*, *Counter 001*, *Department → Code*). The **Example** shows the result live, e.g. `VIS-20261210-001`. Choose when the counter starts again: never, every day, every month, every year, or separately for each date. |
| Save with status | E.g. *Booked*. |
| Message after saving | What the bot says; add details with the buttons, e.g. *Visit booked. Number {{visit_no}} on {{visit_date:DD MMM YYYY}}.* Optional Hindi. |
| Limit per person | E.g. at most 2 per mobile number in 1 day. |
| Send a notification | An SMS to the visitor, or the details to another system's web address (webhook). |

**Check status and Cancel settings:** choose the detail the visitor must give with their reference number (usually *Mobile number*). For cancelling, also choose the new status (*Cancelled*), which statuses can be cancelled (*Booked*), and the message. Nobody can see or cancel someone else's booking.

Click **Save**. If something is missing, a **Please fix** box names the block. Then use **Try it** at the bottom: fill in example details like a visitor would and click **Try**. With *Practice run* ticked nothing is saved; the box shows **It works** with the reference number, or **The bot would refuse** with the message the visitor would see.

**Advanced:** *Edit as JSON* shows the exact settings, for options the simple editor doesn't offer (the steps are described in `docs/SYSTEM_DESIGN.md` §9). Actions that use such options open as JSON automatically, so nothing is lost. "Read from another system" is always set up as JSON (a SELECT query or a REST path, with the parameters the bot asks for). **Token rules** shows every reference-number counter in use.

## Step 7: Test in the Playground

The Playground chats with the **saved draft**, so you can try changes before visitors see them. Pick the organization (top left) and the bot (top right); use **Reset session** to start a fresh chat after changing settings.

The **Debug trace** on the right explains every reply: the model, language, tokens and latency, the knowledge passages it retrieved (*Retrieved chunks*) and the actions it called (*Tool calls*). Records saved here are real: delete test bookings in the Data browser afterwards.

Run this script and tick each line:

- [ ] "hi": the greeting uses the right bot and institution name
- [ ] A question answered in a document ("What documents are needed for admission?"): correct answer with a [1] citation, one retrieved chunk or more
- [ ] A catalogue question ("What is the fee for Class 6?"): answer from the record, a `list_...` tool call
- [ ] Something not in your material ("Do you have a swimming pool?" if it isn't mentioned): the bot says it doesn't know and offers the contact
- [ ] A full booking: the bot asks for the fields in order, re-asks a wrong phone number (`12345`), shows a masked summary with Confirm/Edit, and after Confirm shows a token such as `VIS-20261210-001`
- [ ] A rule failure: a full slot, a closed day or a duplicate booking gives your message
- [ ] A status check and a cancellation with the token and phone; a wrong phone gives "not found"
- [ ] The same questions in Hindi and in Hinglish ("fees kitni hai class 6 ki?")

When an answer is wrong: missing or wrong passages → improve the document or add a Q&A pair (step 4); wrong tool or fields → sharpen the action's *when to use it* sentence or the system prompt; wrong tone → persona and tone.

**Try a voice call.** Click **🎙 Voice call** at the top of the Playground and allow the microphone. Speak normally (English, Hindi or Hinglish); you can interrupt the bot. Your words and its replies appear as text. Book something by voice: the bot reads the summary and asks to confirm; say "yes" / "haan" or tap **Confirm**. Click **End call** when done. This works on the draft even before voice is turned on for visitors.

## Step 8: Publish and put the bot on the website

**Publish:** in **Bot builder** click **Publish**. The bot becomes *live* as version v1; new chats use it, chats already open keep their version. Publish again after any change to settings, entities or actions. Under **Versions** you can bring back an older version (it is published as a new version).

**Website widget:** open **Channels**.

1. Set the widget's look: title, colour, side of the page, launcher text.
2. Click **Create key** (public widget key) and list every website allowed to show the bot, e.g. `https://www.loyola.edu.in` and `https://loyola.edu.in`. The key is shown once: copy it.
3. Give the web developer this line to paste before `</body>` on every page:

```html
<script src="https://<your-server>/widget.js" data-bot="admissions" data-key="pk_live_..." defer></script>
```

`data-bot` is the bot's slug and `data-key` the key you copied. A website not in the key's list cannot use it, so a copied key is useless elsewhere. **Edit sites** changes the list; **Revoke** disables the key at once.

**Full-page chat link:** `https://<your-server>/c/admissions?k=pk_live_...`. Put it in a QR code at the reception desk, on posters, or in an Instagram or WhatsApp bio.

**WhatsApp (optional, org admin):** needs a Meta WhatsApp Business number. Add two secrets: the access token (*API token*) and the Meta app secret (*Webhook secret*). Then on **Channels** → WhatsApp enter the phone number ID, and paste the shown callback URL and verify token into the Meta app, subscribed to `messages`. The same bot answers there, with buttons for Confirm/Edit. This has only been tested with simulated Meta messages so far.

**Before the website goes live**, the server needs HTTPS and its real domain in `PUBLIC_ORIGINS` and `CORS_ORIGINS` (see the README's production checklist).

**Voice calls for visitors (optional).** In **Bot builder → Voice calls**, tick *Let visitors talk to the bot*, keep the model `gemini-4-live`, choose a voice if you like, and set the longest call (5 minutes is a good start). Publish. A microphone button appears next to **Send** in the chat; the website must be on `https://` for browsers to allow the microphone. Calls are saved in **Conversations** like chats and count towards the monthly token budget.

**Phone calls (optional, Twilio).** To let people phone the bot: (1) on the **Secrets** page add your Twilio *Auth Token* as an `api_token` secret; (2) in **Channels → Phone calls (Twilio)** enter the Twilio number (with country code, e.g. `+14155550123`), the *Account SID*, choose the secret, keep *Text the reference number* ticked, and Save; (3) in Twilio Console → Phone Numbers → your number → *Voice configuration*, set *A call comes in* to the webhook address shown on the card (HTTP POST). The bot must be published. Callers confirm a booking by saying "yes"/"haan" or pressing 1, and get the reference number by SMS.

## Step 9: Run it day to day

| Who | Where | What they do |
| --- | --- | --- |
| Operators | **Conversations** | Live inbox; chats waiting for a person are on top, with a badge in the menu. **Take over** silences the bot and lets you reply; **Hand back to bot** returns the chat. The visitor sees your replies live. |
| Editors | **Data browser** | Keep catalogues current (fees, seats, doctors), see and update bookings, export lists for the front desk |
| Editors | **Analytics** | Conversations, bookings per day, resolution and handoff rates, feedback, tokens and cost, top questions |
| Editors | **Analytics → unanswered** | Questions the bot couldn't answer and replies marked thumbs-down: **Answer** turns one into a Q&A pair, **Dismiss** clears it. Check weekly. |
| Org admin | **Organizations & users** | Members, retention, token usage this month, *Reset 2FA* for someone who lost their phone |
| Org admin | **Audit log** | Who changed what, and when |
| Everyone | **My account** (click your email) | Change password; turn on two-factor login with an authenticator app (recommended for org admins) |

To let the bot hand chats to staff itself, turn on **Human handoff** in the Bot builder (business hours and contact) and publish; it then passes the chat on when a visitor asks for a person or the bot can't help.

**To copy a bot to another organization**, use **Templates** → **Download** (export) and **Import** in the other organization. Bookings and secrets are not copied: add the secret again there and select it in the bot.

## Worked example: a dental clinic from a blank bot

There is no dental template, so this example builds every part by hand in about an hour. The same pattern fits any institution: catalogues the bot lists, one form it fills, a booking action, a lookup and a cancel.

**1. Organization.** Name `Smile Dental Clinic`, slug `smile-dental`. Members: the owner as org admin, the receptionist as editor and operator.

**2. Secret.** `gemini-key`, kind *LLM API key*.

**3. Bot.** Create bot: name `Muskaan - Smile Dental`, slug `smile`.

- Persona: *You are Muskaan, the polite front-desk assistant of {{org_name}}.*
- Greeting: *Hello! I can tell you about our treatments and charges, or book a dental appointment.*
- Quick replies: Treatments and charges / Book appointment / Clinic timings
- Languages: en, hi, auto. Fallback: *Sorry, please call us on 98765 43210.* Disclaimer: *This bot does not give medical advice.*
- Model: Gemini `gemini-2.5-flash`, key `gemini-key`; embeddings Gemini `gemini-embedding-001`, key `gemini-key`.
- System prompt:

```
Help patients with treatments, charges, clinic timings and dentists, and book, check or cancel appointments.
For treatments and charges use list_treatment; for dentists use list_dentist. For clinic rules and aftercare use the documents.
When booking, ask for the patient's name and the 10-digit mobile number together, then the dentist or treatment, then the date.
Never diagnose or suggest medicines; for severe pain or swelling ask them to call the clinic.
```

**4. Knowledge.** Upload `clinic-info.pdf` (timings, address, parking, payment modes, cancellation policy) and add Q&A pairs:

- *Do you accept card and UPI?* → *Yes: cash, all cards and UPI.*
- *What are the clinic timings?* → *10 am to 8 pm, Monday to Saturday. Closed on Sunday.*

**5. Lists & forms.**

| Name | Kind | Fields (kind) |
| --- | --- | --- |
| Treatment | List | Name (short text, required), Price from (amount), Duration minutes (whole number), Notes (paragraph) |
| Dentist | List | Name (short text), Code (short text: AM, RK), Specialty (short text), Working days (choice list, several: Mon to Sat), Daily capacity (whole number) |
| Appointment | Form | Reference number, Full name, Mobile number (Indian 10-digit, private), Dentist (link to Dentist, required), Treatment (link to Treatment), Date (tomorrow to 30 days ahead), Status (Booked, Cancelled, Done) |

Create Treatment and Dentist first as *A list the bot reads*. Then create Appointment as *A form the bot fills in*, keep Full name, Mobile number and Date ticked, and tick both lists under "link each entry". Afterwards, edit the Date field and set *Earliest date allowed* to *Tomorrow*, and untick *The bot must ask for this* on Treatment.

Import Treatments from Excel with columns `name, price_from, duration_minutes`: e.g. Scaling and polishing, 800, 30; Root canal, 4500, 60; Tooth extraction, 1000, 30. Add the two dentists by hand: Dr Anita Mehra (AM, Mon Wed Fri, 12 a day) and Dr Rahul Kumar (RK, Tue Thu Sat, 12 a day).

**6. Bot actions.**

*Book or register* on Appointment. When to use: *Book a dental appointment with a dentist on a date. Use when the user wants to book, fix or schedule a visit.* Then:

- **Details the bot collects:** Full name, Mobile number, Dentist (find by name), Treatment, Date.
- **Only on open days:** on; open days from *Dentist → Working days*; message *{{dentist.name}} is in the clinic on {{dentist.working_days}}. Please choose one of those days.*
- **Limit how many:** on; count bookings with the same *Date*, also the same *Dentist*; most allowed: *a number from the linked entry*, *Dentist → Daily capacity*; only *Booked*.
- **Stop double bookings:** same Mobile number and Date, status Booked.
- **Reference number:** `SD-{dentist.code}-{date:YYYYMMDD}-{seq:02}` (type `SD-` and use the buttons), starting again *separately for each Dentist → Code and date*. The example shows `SD-AM-20261216-01`.
- **Save with status:** Booked. **Message after saving:** *Booked. Token {{reference_number}} with {{dentist.name}} on {{date:DD MMM YYYY}}. Please arrive 10 minutes early.*
- **Limit per person:** 2 per Mobile number in 1 day.

Add *Check status* on Appointment (proof: Mobile number) and *Cancel or change status* (to Cancelled, only from Booked). Save each and run a practice **Try** with Dr Anita on a Tuesday: it should say *The bot would refuse* with the open-days message.

**7. Test** with the step 7 script. A good booking looks like this:

> **Patient:** I want to see Dr Rahul next Tuesday for cleaning
> **Muskaan:** Sure. May I have the patient's name and 10-digit mobile number?
> **Patient:** Priya Singh, 98765 12345
> **Muskaan:** Please confirm: Priya Singh, 98xxxxxx45, Dr Rahul Kumar, Scaling and polishing, Tue 15 Dec 2026. [Confirm] [Edit]
> **Patient:** *taps Confirm*
> **Muskaan:** Booked. Token SD-RK-20261215-01 with Dr Rahul Kumar on 15 Dec 2026. Please arrive 10 minutes early.

Asking for Dr Anita on a Tuesday should get *"Dr Anita Mehra is in the clinic on Mon, Wed, Fri"*.

**8. Publish**, create a widget key for `https://smiledental.in`, paste the script tag on the site and print the `/c/smile` link as a QR code for the waiting room.

**9. Run.** The receptionist checks today's bookings in the Data browser each morning, marks them Done, and reviews unanswered questions on Fridays.

## Checklist and troubleshooting

**Go-live checklist for a new organization:**

- [ ] Organization name spelled exactly as the institution writes it
- [ ] Members added with the right roles; org admins have two-factor login on
- [ ] Gemini key saved as a secret and selected in the bot (model and embeddings)
- [ ] Persona, greeting, fallback message with a real phone number, disclaimer
- [ ] Knowledge sources all *ready*; test search finds the right passages
- [ ] Catalogue records complete and current
- [ ] Every action saved without errors and dry-run tested
- [ ] Playground script from step 7 passes, in English and Hindi
- [ ] Test bookings deleted from the Data browser
- [ ] Published; widget key limited to the institution's websites; embed code on the site
- [ ] Retention and token budget set; operators know the Conversations page

| Symptom | Cause | Fix |
| --- | --- | --- |
| The bot says the wrong institution's name | The bot was created in another organization | Create it in the right organization, or move it (export and import) |
| "I don't know" to a question the documents answer | Passage not found, or the source isn't *ready* | Check the source status, try the test search, add a Q&A pair in the visitors' words |
| Replies are the fallback message | Model key missing or wrong, or the monthly token budget is used up | Check the key secret in the bot; check usage on *Organizations & users* |
| A Playground fix doesn't show on the website | Only the draft changed | **Publish** |
| The widget doesn't appear on the website | Website not in the key's list, bot not live, or wrong slug in the script tag | **Edit sites** on the key (exact address with `https://`), publish, check `data-bot` |
| The bot never offers booking | Action's *when to use it* sentence is vague, or the form lacks *The bot can fill it in* | Make the sentence specific; tick the permission; publish |
| Booking fails with a rule message | A step blocked it: closed day, full capacity, duplicate, rate limit | Check the message; change the entry (e.g. working days, capacity) or the block in **Bot actions** |
| Wrong field asked or values rejected | Field type, regex or Earliest/Latest dates | Fix the field on **Lists & forms**, then publish |
| Status check says "not found" | Token and phone don't match one record | Ask the visitor for the phone used when booking |
| A file stays *failed* | Scanned document with no Gemini key, unsupported type, or over 20 MB | Select a Gemini key, convert the file, or split it |
| A new user can't sign in | Temporary password not shared, or the account is in another organization | Org admin uses *Reset password* on the member |

The project's README covers server setup, backups and the production checklist; `docs/SYSTEM_DESIGN.md` is the full technical design.
