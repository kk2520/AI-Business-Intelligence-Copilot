# MySQL setup guide

The **Database** page opens tables from MySQL and can store the current dataset as a new
table. **SQL Copilot** can query the same connection. Both are optional.

## 1. Install MySQL on Windows

1. Download MySQL Community Server 8.0 or newer from
   <https://dev.mysql.com/downloads/installer/> and install **MySQL Server**.
2. Choose a strong root password. Keep "Start the server at system startup" if you like.
3. Open **MySQL 8.0 Command Line Client** and sign in with the root password.

## 2. Create a database and two accounts

Do not use `root` in the app. An account that can only read cannot damage anything, even
if something in the app goes wrong.

```sql
CREATE DATABASE business CHARACTER SET utf8mb4;

-- For daily use: browsing, analysis and SQL Copilot.
CREATE USER 'bi_reader'@'localhost' IDENTIFIED BY 'choose-a-strong-password';
GRANT SELECT ON business.* TO 'bi_reader'@'localhost';

-- Only for the "Import current dataset" tab.
CREATE USER 'bi_importer'@'localhost' IDENTIFIED BY 'choose-another-password';
GRANT SELECT, INSERT, UPDATE, CREATE, ALTER, DROP, INDEX ON business.* TO 'bi_importer'@'localhost';
```

## 3. Connect

Open **Database** in the app and fill in the form. To have it filled in, copy
`.env.example` to `.env` and set the `MYSQL_*` lines. `.env` is ignored by Git.

For a server on another computer, turn on **TLS** (`MYSQL_TLS=true`). The app then checks
the server's certificate, so it must be signed by an authority that your computer trusts.

## What the app does and does not do

| Topic | Behaviour |
|---|---|
| Reading | Through a session that MySQL itself keeps read-only |
| Row limit | You choose it (10,000 to 1,000,000). A cut-off table is clearly marked |
| Imports | Only after you press the button. Rows are sent in parts of 5,000 |
| Existing tables | Never changed. "Replace" only works for tables this app created |
| A failed import | The new table is removed; an older table stays as it was |
| Check | The rows in the database are counted after every import |
| History | Stored in the table `bi_import_log`, with the origin of every column |
| Password | Kept in the memory of your session; never saved, shown or logged |

## Problems

| Message | What to do |
|---|---|
| The server could not be reached | Start the `MySQL80` service; check host and port |
| The user name or password was not accepted | Check both; accounts are tied to a host such as `localhost` |
| No permission for that database or action | Repeat the `GRANT` lines above |
| The server's certificate was not accepted | Use a trusted certificate, or turn TLS off for a server on your own computer |
