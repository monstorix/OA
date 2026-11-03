# CODEBUDDY.md

This file provides guidance to CodeBuddy when working with code in this repository.

## Project Overview

那坡电视台稿件管理系统 — a legacy Classic ASP (VBScript) news/manuscript management system. There is no build system, package manager, bundler, or test suite. All logic lives in server-side `.asp` pages rendered directly by IIS.

## Running / Deploying

- Requires **IIS on Windows** with Classic ASP enabled (no dev server, no build step — pages execute in place).
- Database is **MySQL/MariaDB** (`gjxt` database) accessed via the MySQL ODBC driver. The identical connection string (including credentials) is duplicated in **four** files: `conn.asp` (root — also declares `Option Explicit` page-wide), `conn1.asp` (orphan, kept for compatibility), `ASPdoc/conn.asp`, and `admin/conn.asp` (which additionally runs a legacy request-filter that `Response.End`s on blacklisted substrings). Changing DB location requires editing all four.
- Entry pages: `index.asp` (frameset), `login.asp` (login form posting to `loginsave.asp`).

## Architecture

### Big picture

Frames-based Classic ASP application:

- `index.asp` / `guanli.asp` — HTML5 pages using **named iframes** (`leftFrame` 170px nav + `mainFrame` content; links use `target="mainFrame"`, logout/exit use `target="_top"`). `guanli.asp` branches: when `Session("user") = "admin"` it loads the `admin/` folder variants (`admin/fi.asp`, `admin/admin.asp`); otherwise the root `fi.asp` + `admin.asp`. `loginsave.asp` redirects here after 2 seconds via `meta refresh`.
- `fi.asp` — left navigation, rendered per the user's role.
- `admin.asp` — main workspace frame.
- `gjgl.asp` (稿件管理) and root-level action pages (`DocEdit.asp`, `getdoc.asp`, `delDoc.asp`, `insert_user.asp`, `edit_user.asp`, `delete_user.asp`, `dele_user_doing.asp`, `dele_bumeng.asp`, `edit_config.asp`, etc.) each perform one DB operation and redirect or emit a small HTML/JS response. Business logic is spread across these pages, not centralized.

### Authentication & authorization

- `loginsave.asp` reads `name`/`pass` from POST, uppercase-MD5-hashes the password (via `Md5.inc`), queries the `oauser` table, and sets Session variables on success:
  - `session("jb")` — role code from the `用户类别` column: 总监→`fz`, 记者→`jz`, 管理员→`admin`, 制片人→`zp`.
  - Also `user_id`, `user_name`(部门), `user_bmbh`(部门编号), `user_lb`(用户类别), `user_qx`(权限), `user_xh`(序号), `user`, plus cookie `ryuser`.
- Other pages gate access by checking these session values after `<!--#include file="conn.asp" -->`.
- Input filtering is primitive (blocks `'` and `&` in usernames only); SQL is string-concatenated. Preserve existing behavior when editing, but be aware of this.

### Database conventions

- Table and column names are **Chinese** (e.g. `oauser`.`用户名`, `密码`, `用户类别`, `部门`, `权限`). Keep column names exact — they are not ASCII identifiers.
- All four connection includes point to the same MariaDB/MySQL `gjxt` database; only `conn.asp` (root) enables `Option Explicit`, the others must not be used to bring it into pages with undeclared variables.
- **Pagination rule**: do NOT use ADO cursor pagination (`PageSize`/`AbsolutePage`) — the MySQL ODBC driver downgrades server-side cursors to forward-only, silently breaking it. All list pages use MySQL-native pagination: `SELECT COUNT(*)` for the total plus `SELECT ... LIMIT offset, rows` for the page (works in SQLite too). Note: the manuscript category column in `doc` was originally named `Column` (a MySQL reserved word); it has been **renamed to `lanmu`** in the database — use `lanmu` in all queries.
- **BLOB update rule**: never write large fields (e.g. `doc.DocContent`) via `rs.Update` on an adOpenKeyset/adOpenStatic cursor — ADO optimistic locking puts the entire row (BLOB included) into the WHERE clause, causing timeouts/lock waits on MySQL. Use `ADODB.Command` with `adLongVarBinary` (204) parameters and a primary-key-only WHERE, as in `savedoc.asp`. Query blobs only by named column (`SELECT DocContent ...`, as in `getdoc.asp`); never `SELECT *` on the `doc` table.
- **BinaryWrite rule**: when outputting a field via `Response.BinaryWrite`, always assign the field value to a variable first (`blob = rs("col").Value` then `Response.BinaryWrite blob`). The inline form `Response.BinaryWrite rs("col").Value` — a Sub call whose argument is a parameterized default-property access followed by a member access — triggers an ASP **compiler** "Object required" error. (This is not a cursor/runtime issue.)
- **Reporter rule**: `doc.Reporter` is an **INT storing the author's user id** (references `oauser.id`) — never write user names into it. `DocEdit.asp` submits `Session("user_id")` via a hidden field and displays the resolved name; `gjgl.asp`/`search.asp` resolve names via `LEFT JOIN oauser u ON d.Reporter = u.id` (alias `u.用户名 AS reporterName` — always qualify `ORDER BY d.id` when joining, since both tables have `id`). The legacy `docjl` name-registration table is no longer written to (redundant with the Reporter column).
- **SQL dialect rule**: write portable SQL targeting MySQL/MariaDB (near-SQLite standard) — booleans as `1`/`0` (never Access `true`/`false` in SQL strings), date literals quoted `'2024-01-01'` (never Access `#...#`), `LIKE '%x%'` with single `%`, no trailing semicolons inside SQL strings, no Access-only functions. ADO-level field writes (`rs("col") = True/False`, `Now()`) are fine — the ODBC driver converts them.
- **Known broken pages** (Access-era leftovers, not yet repaired): `edit_user.asp` / `insert_user.asp` / `edit_config.asp` assign variables without `Dim` (fails under `Option Explicit` from `conn.asp`) and still use HTML4 markup.
- **Variable declaration rule**: `Option Explicit` (via `conn.asp`) is page-wide and includes are textually merged — `sy.asp` declares `rssy/qx/sql/i/rs`, `config.asp` declares `appPath/tmpPath/n`; pages including them must never re-`Dim` those names or the page fails to compile ("Name redefined").

### Document preview / editing

- **Editor**: document editing uses **WangEditor-Next** (standard JS build via jsDelivr CDN: `@wangeditor-next/editor@6.3.0/dist/index.js` + `dist/css/style.css`, global `window.wangEditor`). `DocEdit.asp` mounts `createEditor`/`createToolbar` into `#editor-container`/`#toolbar-container`; on submit the editor's `getHtml()` is synced to a hidden `<textarea name="EditorContent">` and the form POSTs to `savedoc.asp`. `savedoc.asp` saves the HTML into `doc.DocContent`, which is now a **LONGTEXT column storing HTML** (the legacy WebOffice binary blob era is over; `getdoc.asp` and the `WebOffice/` binaries were removed along with the control). `doc.id` is NOT auto-increment — new rows compute the next id via `SELECT COALESCE(MAX(id),0)+1`.
- `template/` holds document templates; uploaded/edited docs are managed through the Doc* pages.

### Assets & config

- `images/`, `css/`, `Config/` (CSS/JS), `lang/` (JS language strings), `selectdate/` (date-picker GIFs).
- `data/` contains legacy `.mdb`/`.db` files — current DB is MySQL, treat these as historical.
- `admin/` holds only the super-admin variants of the frames (`admin.asp`, `fi.asp`, plus the legacy `guanli.asp`/`conn.asp`). User management lives in the **root**: `userlist.asp` (paginated list, merged from the removed `admin/system_*` pages), `insert_user.asp`, `edit_user.asp`, `delete_user.asp` + `dele_user_doing.asp`, `edit_config.asp` (departments). All operate on the `oauser`/`bumeng` tables and are gated by `session("jb") = "admin"`.

## Code conventions

- Server script: `<% @language="vbscript" %>` + `Option Explicit` in includes; HTML output is UTF-8 (`charset=utf-8`).
- Old pages use presentational HTML 4 style (tables for layout, inline styles, `bgcolor`, MS-Office-generated markup with `id="tableN"`). When refactoring a page to HTML5, preserve: form field `name` attributes (server reads them via `request()`), the POST target, include files, and any Chinese text — do not rename server-side identifiers.
- JavaScript in pages is plain ES5 (some pages still use `language="JavaScript1.2"` and VBScript client blocks); keep new client code dependency-free.
