# OA

A broadcast TV station/converged media center manuscript system architecture rewritten with LLM.

## Core Stack

- Django 5
- PostgreSQL 18

## History

This system architecture originated from the “TV Station Manuscript System” developed by Lü Jing. The original system was written in Classic ASP/Access and included an ActiveX control for document entry (usually Dianju WebOffice), which tightly bound it to Internet Explorer. As its technology stack no longer met recent security and user-experience requirements, this project was launched in September 2026 to losslessly migrate the original project's logic to a modern technology stack. Initially, for data compatibility, the project used AxonASP/MySQL to retain most of the legacy business logic (see the v1 branch). However, because real-world scalability requirements exceeded expectations, the project was completely rewritten in Django in November 2026 and equipped with a modern API.

## License

This project is licensed under the GPL-3.0 License.
