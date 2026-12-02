@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo === 공지 줍줍 · 로컬 AI(Ollama) 꿀전공/꿀교양 분석기 ===
python pipeline\analyze_syllabi.py %*
echo.
if exist honey_courses_report.html (
  echo 브라우저에서 분석 리포트를 여는 중...
  start "" honey_courses_report.html
)
pause
