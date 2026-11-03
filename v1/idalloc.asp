<%
' idalloc.asp — 通用"最小可用ID"分配器（ID 断层复用机制）
' 背景：自增列（oauser/tags）删除数据后 ID 不复用，长期累积产生断层；
'       doc.id 虽为手动分配，旧逻辑 MAX+1 同样只在尾部追加。
' 机制：插入时显式指定 ID——
'   1. 优先取最小空闲 ID（含 ID=1 起始的洞），即"填洞"；
'   2. 引用守卫：候选 ID 若仍被引用表占用（如 oauser.id 被 doc.Reporter 引用、
'      tags.id 被 doc_tags.tags_id 引用），跳过不复用，避免复用后新旧数据错挂；
'   3. 所有候选均不可用时回退 MAX(id)+1（正常追加）。
' 用法：NextFreeId(conn, "表名", "引用表名或空串", "引用字段名或空串")
' 说明：表名/字段名均为本站代码常量而非用户输入；并发极低（单用户操作），
'       极小概率并发同号冲突由主键约束兜底。
Function NextFreeId(ByVal cn, ByVal tableName, ByVal refTable, ByVal refField)
    Dim rs, sql, guard
    guard = ""
    If refTable <> "" And refField <> "" Then
        guard = " AND NOT EXISTS (SELECT 1 FROM " & refTable & " WHERE " & refField & " = g.gap)"
    End If
    sql = "SELECT COALESCE(" & _
          "  (SELECT MIN(g.gap) FROM (" & _
          "    SELECT a.id + 1 AS gap FROM " & tableName & " a LEFT JOIN " & tableName & " b ON b.id = a.id + 1 WHERE b.id IS NULL" & _
          "    UNION ALL" & _
          "    SELECT 1 AS gap FROM (SELECT 1 AS one) x WHERE NOT EXISTS (SELECT 1 FROM " & tableName & " WHERE id = 1)" & _
          "  ) g WHERE 1=1" & guard & ")," & _
          "  (SELECT COALESCE(MAX(id), 0) + 1 FROM " & tableName & ")" & _
          ") AS freeId"
    Set rs = cn.Execute(sql)
    NextFreeId = CLng(rs("freeId") & "")
    rs.Close
    Set rs = Nothing
End Function

' 【CONN_MODE Stage B1】G3DB 版分配器：同一 SQL 经 g3.Query 下发（g3conn 的
' ? 占位改写不涉及本语句——纯字面 SQL）。调用前提 g3Ready=True（调用方
' 处于 G3DB 分支）；g3 查询失败（静默，探针实证）返回 0——MySQL 语义下
' INSERT id=0 触发自增生成，等效 MAX+1 兜底，不会写坏数据
Function NextFreeIdG3(ByVal g3obj, ByVal tableName, ByVal refTable, ByVal refField)
    Dim rs, sql, guard
    NextFreeIdG3 = 0
    guard = ""
    If refTable <> "" And refField <> "" Then
        guard = " AND NOT EXISTS (SELECT 1 FROM " & refTable & " WHERE " & refField & " = g.gap)"
    End If
    sql = "SELECT COALESCE(" & _
          "  (SELECT MIN(g.gap) FROM (" & _
          "    SELECT a.id + 1 AS gap FROM " & tableName & " a LEFT JOIN " & tableName & " b ON b.id = a.id + 1 WHERE b.id IS NULL" & _
          "    UNION ALL" & _
          "    SELECT 1 AS gap FROM (SELECT 1 AS one) x WHERE NOT EXISTS (SELECT 1 FROM " & tableName & " WHERE id = 1)" & _
          "  ) g WHERE 1=1" & guard & ")," & _
          "  (SELECT COALESCE(MAX(id), 0) + 1 FROM " & tableName & ")" & _
          ") AS freeId"
    Set rs = g3obj.Query(sql)
    If IsEmpty(rs) Then Exit Function
    If rs.EOF Then
        rs.Close
        Set rs = Nothing
        Exit Function
    End If
    If IsNumeric(rs("freeId") & "") Then NextFreeIdG3 = CLng(rs("freeId") & "")
    rs.Close
    Set rs = Nothing
End Function
%>
