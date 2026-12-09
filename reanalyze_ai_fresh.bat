@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo ========================================================
echo   공지 줍줍 - 수집 데이터 유지 + 로컬 AI 재분석 실행기
echo ========================================================
echo.
echo   [1] 변경/후기 추가 과목만 AI 재분석 (추천)
echo   [2] AI 로직 변경 후 전 과목 처음부터 재분석 (--no-cache)
echo   [3] AI 호출 없이 최신 수집본+캐시로 리포트만 즉시 갱신
echo.
set /p MODE="번호를 선택하세요 (기본 1): "
if "%MODE%"=="2" goto FULL
if "%MODE%"=="3" goto CACHED

:CHANGED
echo.
echo 변경된 과목만 로컬 AI(qwen3:8b)로 재분석합니다...
python -u pipeline\analyze_syllabi.py
goto DONE

:FULL
echo.
echo 캐시를 무시하고 전 과목을 처음부터 다시 분석합니다...
python -u pipeline\analyze_syllabi.py --no-cache
goto DONE

:CACHED
echo.
echo 기존 AI 캐시와 최신 수집 데이터로 리포트를 갱신합니다...
python -u pipeline\analyze_syllabi.py --cached-only

:DONE
echo.
if exist honey_courses_report.html (
  echo 브라우저에서 분석 리포트를 여는 중...
  start "" honey_courses_report.html
)
pause
