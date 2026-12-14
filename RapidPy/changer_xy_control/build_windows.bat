@echo off
echo Changer XY Control has been replaced by XYZ Control in the Windows suite.
call "%~dp0..\xyz_control\build_windows.bat"
exit /b %errorlevel%
