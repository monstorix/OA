# -*- coding: utf-8 -*-
import io

P = \"core/docs_list.py\"
s = io.open(P, encoding=\"utf-8\", newline=\"\").read()
crlf = \"\r\n\" in s
lines = s.replace(\"\r\n\", \"\n\").split(\"\n\")

start = next(i for i, l in enumerate(lines) if l.startswith(\"def archive_view\"))
end = next(i for i, l in enumerate(lines) if i > start and l.startswith(\"@role_required()\"))

NEW = chr(10).join([
    chr(34)*3 + 
    
])
