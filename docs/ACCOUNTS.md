# Accounts and access

Accounts are **off** by default, because the app normally runs on your own computer. Turn
them on before other people can reach the app.

## Turn accounts on

```powershell
conda activate bi-copilot
python tools/create_admin.py       # type the password; it is not shown
```

Then set `APP_AUTH_ENABLED=true` in `.env` and restart the app. The administrator adds the
other users under **Settings > Users**. They must choose their own password at the first
sign-in. There is no public registration and no password reset by e-mail.

## Who can do what

| Action | User | Administrator |
|---|---|---|
| Analyse uploads, reports, Copilot | Yes | Yes |
| Save, open and delete own datasets | Yes | Yes |
| Open datasets of other people in the app | No | No |
| Connect to MySQL | No | Yes |
| Manage users, read the audit log | No | Yes |

Whoever manages the server or its database can still read stored data directly. The app
does not encrypt saved datasets itself; use the encryption of the disk or the database.

## How it is protected

| Topic | Solution |
|---|---|
| Passwords | scrypt from Python's standard library, with a random salt for each user (n=32768, r=8, p=3) |
| Rules | 12 to 128 characters, without the user name, no very common words |
| Guessing | An account is locked for 15 minutes after 5 mistakes. All failures show the same message |
| Sessions | In the memory of the server. Reloading the page or closing the tab signs out. No cookie or token is stored |
| Ending access | A changed password, role or a deactivated account ends open sessions at the next click |
| Idle time | 60 minutes, or `APP_IDLE_MINUTES` |
| Separation | Every dataset query contains the ID of the user; tests try to break it |
| Audit log | Sign-ins, account changes, saved and opened datasets, database use, reports, SQL and Claude use. Never passwords or data |

## Where it is stored

By default in `data/app/app.db` (SQLite, ignored by Git). For a server, set
`APP_DATABASE_URL` to a MySQL database that is **separate** from your business data:

```sql
CREATE DATABASE bi_app CHARACTER SET utf8mb4;
CREATE USER 'bi_app'@'localhost' IDENTIFIED BY 'choose-a-strong-password';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, INDEX, REFERENCES ON bi_app.* TO 'bi_app'@'localhost';
```

```
APP_DATABASE_URL=mysql+pymysql://bi_app:PASSWORD@localhost:3306/bi_app?charset=utf8mb4
```

Write special characters in the password in URL form, such as `%40` for `@`. MySQL limits
the size of one saved dataset with `max_allowed_packet` (64 MB by default).

## Limits

- For a company, a sign-in service such as Microsoft Entra ID adds multi-factor sign-in and
  central control. Streamlit supports it with `st.login`, which needs the package
  `Authlib`. That is a decision for the owner and is not built.
- Because failed attempts lock an account, somebody who knows a user name can lock it on
  purpose. A sign-in service or a limit per address in front of the app prevents that.
