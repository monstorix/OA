<%
	dim appPath
	Dim tmpPath
	Dim n

	appPath = "http://"  & Request.ServerVariables("HTTP_HOST") & Request.ServerVariables("PATH_INFO")
	For n = Len(appPath) To 0 Step -1
		If Mid(appPath,n,1) = "/" then
			tmpPath = left(appPath,n-1)
			Exit For
		End If
	Next
	' Application 为全进程共享 map，引擎层对并发读写无完备锁保护——本页被
	' search/gjgl/DocEdit 等最热页面包含，旧版每请求无条件写入曾使共享 map
	' 写竞态常态化（生产环境触发 AxonASP Go fatal: concurrent map iteration
	' and map write）。值恒定时先无锁比对命中即返回，仅首次/变化时短暂持锁
	' 双检写入，消除每请求一次的共享写
	If Application("appPath") & "" <> tmpPath Then
		Application.Lock
		If Application("appPath") & "" <> tmpPath Then
			Application("appPath") = tmpPath
		End If
		Application.Unlock
	End If
	'Response.write(Application("appPath") & "<br>")
%>