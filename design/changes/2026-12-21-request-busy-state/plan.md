# Plan: request busy state (D172)

1. Failing tests first: `tests/test_request_working.py` (A1-A3, A6) and two page tests in `web/src/pages/requests.test.tsx` (A4, A5).
2. `prism/core/change_requests.py`: an in-memory map of the action running on each request, set and cleared by the
   existing request-scope wrapper of every public action; refuse a second action from another thread; nested calls
   in the same thread pass. `get_request` adds `working`. `send_back` refuses an empty send with a plain reason.
3. `web/src/pages/RequestPage.tsx`: poll every 2 s while `working`; buttons off while `working`; status bar text;
   read again on window focus and after a refused action.
4. D172 in `docs/decisions.md`; `make verify`.
