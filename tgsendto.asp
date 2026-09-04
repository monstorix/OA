<!--#include file="conn.asp"-->
<%			set rs=server.createobject("ADODB.recordset") 
			sql="select * from ddd where id="&request("id")
			rs.Open sql,conn,1,3
			if session("jb")="zp" then
			if rs.eof then
                      response.write "没有申请审核，错误!"
                      response.redirect("list.asp?classid="&Session("classid"))
                        else
	                rs("zprspip")=Request.ServerVariables("REMOTE_HOST")
		        rs("zprmz")=session("user")
		        rs("zprsp")=true
				rs("zpsfnew")=true
		        rs("zprspsj")=now()
				rs("zptgbz")=request("btg")
			rs.update
			end if
			end if
			if session("jb")="fz" then
			if rs.eof then
                      response.write "没有申请审核，错误!"
                      response.redirect("list.asp?classid="&Session("classid"))
                        else
	                rs("fzspip")=Request.ServerVariables("REMOTE_HOST")
		        rs("fzmz")=session("user")
		        rs("fzsp")=true
				rs("fzsfnew")=true
		        rs("fzspsj")=now()
				rs("fztgbz")=request("btg")
			rs.update
			end if
			end if
			if session("jb")="zj" then
			if rs.eof then
                      response.write "没有申请审核，错误!"
                      response.redirect("list.asp?classid="&Session("classid"))
                        else
	                rs("zjspip")=Request.ServerVariables("REMOTE_HOST")
		        rs("zjmz")=session("user")
		        rs("zjsp")=true
				rs("zjsfnew")=true
		        rs("zjspsj")=now()
				rs("zjtgbz")=request("btg")
			rs.update
			end if
			end if
			rs.update
			rs.Close
 
           set rs=nothing
			conn.close
			
%>
