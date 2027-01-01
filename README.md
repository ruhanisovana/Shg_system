Bengali SHG Management System

Features

- Multiple SHGs, each with separate collectors, members and financial records.
- Collector login using group name, collector name and a shared 6-digit group PIN.
- Bengali-first dashboard with written transaction entry.
- Separate savings, principal repayment and actual interest entries.
- Group bank-loan register and allocation to members.
- Member-wise ledger, month-wise history and outstanding principal.
- SMS composer link after a saved transaction.
- Existing SQLite database migration that preserves existing groups, collectors, members and payments.

Important Accounting Rule

Interest is entered as the actual amount charged for that month. The application does not calculate interest automatically.

- Principal repayment reduces outstanding principal.
- Interest does not reduce outstanding principal.
- Savings do not reduce outstanding principal.

Installation

pip install -r requirements.txt
python app.py

Open the following address on the same phone or device running the application:

http://127.0.0.1:5000

Existing Database

For an existing installation, keep:

- "shg.db"
- "shg_secret_key.txt"

Before the first run, create a backup copy of "shg.db".

The application adds new tables and columns and imports existing rows from the old "payments" table into the new ledger once. It does not delete the old "payments" table.

First Use

- If an existing group exists, sign in using its group name, collector name and existing PIN.
- To create a new group, select নতুন দল তৈরি করুন.
- A new group starts with no members or loans.
- All collectors within a group use the same 6-digit group PIN with their individual collector names.
- New collectors added to a group inherit that group's shared PIN.
- Add bank borrowing under ব্যাংক ঋণ and allocate amounts to members.

Voice Entry

Voice entry uses the browser Web Speech API ("bn-IN"). It depends on browser and device support and microphone permission.

Always review the recognized fields before saving. If voice recognition is unavailable, use the written form.

Supported examples:

মিনা সঞ্চয় পাঁচশো টাকা
মিনা আসল এক হাজার টাকা সুদ দুইশো টাকা
মিনা পাঁচশো টাকা সঞ্চয় এবং আসল এক হাজার টাকা

For reliable entries, say the amount immediately before its category.

Example:

মিনা সঞ্চয় পাঁচশো টাকা আসল এক হাজার টাকা সুদ দুইশো টাকা

Review every recognized amount before saving.

SMS

After saving a transaction, the application opens the phone's native SMS composer with a prefilled draft.

- The collector must press Send.
- SMS sending is not automatic.
- The transaction remains saved if the SMS composer is cancelled.

Security and Production

This is a deployable prototype, not a certified financial system.

Before real multi-group public deployment:

- Use PostgreSQL and HTTPS.
- Set a strong "SHG_SECRET_KEY" environment variable.
- Implement verified onboarding and account recovery.
- Add login rate limiting.
- Test database backups and restoration.
- Test group isolation and all financial calculations using fictional data.
- Obtain consent before storing members' phone numbers and financial details.
- Do not upload real member data or the real database to AI coding services.

Technology Stack

- Python
- Flask
- SQLite
- HTML
- CSS
- JavaScript
- Browser Web Speech API
- Gunicorn

License

All rights reserved unless otherwise specified.