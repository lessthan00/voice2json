Unicode true

!include "MUI2.nsh"
!include "FileFunc.nsh"

!define APP_NAME "Voice2JSON"
!define APP_TITLE "语记 Voice2JSON"
!ifndef APP_VERSION
!define APP_VERSION "2.2.0"
!endif
!define APP_PUBLISHER "wsy"
!define APP_EXE "Voice2JSON.exe"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Voice2JSON"

Name "${APP_TITLE}"
OutFile "..\dist\Voice2JSON-${APP_VERSION}-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\Voice2JSON"
InstallDirRegKey HKCU "Software\Voice2JSON" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64

VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "${APP_TITLE}"
VIAddVersionKey /LANG=2052 "FileDescription" "${APP_TITLE} 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "MIT License"

!define MUI_ABORTWARNING
!define MUI_ICON "..\assets\icon.ico"
!define MUI_UNICON "..\assets\icon.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "立即运行 语记 Voice2JSON"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"

LangString DESC_SEC_MAIN ${LANG_SIMPCHINESE} "程序主体（必需）"
LangString DESC_SEC_DESKTOP ${LANG_SIMPCHINESE} "在桌面创建“语记 Voice2JSON”快捷方式"


Section "主程序（必需）" SEC_MAIN
  SectionIn RO
  ; 旧版本仍在运行时会锁住 Voice2JSON.exe，导致静默升级“成功”但文件没被替换
  nsExec::Exec 'taskkill /IM ${APP_EXE}'
  Pop $0
  Sleep 1000
  nsExec::Exec 'taskkill /F /IM ${APP_EXE}'
  Pop $0
  SetOutPath "$INSTDIR"
  File /r "..\dist\Voice2JSON\*.*"

  WriteUninstaller "$INSTDIR\Uninstall.exe"

  CreateDirectory "$SMPROGRAMS\Voice2JSON"
  CreateShortCut "$SMPROGRAMS\Voice2JSON\语记 Voice2JSON.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0 SW_SHOWNORMAL "" "本地离线中文语音转文字"
  CreateShortCut "$SMPROGRAMS\Voice2JSON\卸载 语记 Voice2JSON.lnk" "$INSTDIR\Uninstall.exe"

  WriteRegStr HKCU "Software\Voice2JSON" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP_TITLE}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\App Paths\${APP_EXE}" "" "$INSTDIR\${APP_EXE}"

  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${UNINST_KEY}" "EstimatedSize" "$0"
SectionEnd

Section "桌面快捷方式" SEC_DESKTOP
  CreateShortCut "$DESKTOP\语记 Voice2JSON.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0 SW_SHOWNORMAL "" "本地离线中文语音转文字"
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_MAIN} $(DESC_SEC_MAIN)
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_DESKTOP} $(DESC_SEC_DESKTOP)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Function .onInstSuccess
  ; 首次安装后不强制写数据目录；模型/FFmpeg 由程序首次运行按需下载
FunctionEnd

Section "Uninstall"
  nsExec::Exec 'taskkill /F /IM ${APP_EXE}'
  Pop $0
  Delete "$DESKTOP\语记 Voice2JSON.lnk"
  RMDir /r "$SMPROGRAMS\Voice2JSON"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\App Paths\${APP_EXE}"
  DeleteRegKey HKCU "${UNINST_KEY}"
  DeleteRegKey HKCU "Software\Voice2JSON"
  RMDir /r "$INSTDIR"
  ; 不删除 %LOCALAPPDATA%\Voice2JSON（模型、设置、下载缓存）
SectionEnd
