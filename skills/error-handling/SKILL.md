# Skill: error-handling

Implement consistent error handling in the middleware component's code folder `layout.code` (the folders and file names in `task_context.layout`; the application imports it as `layout.package`): exception handlers returning JSON `{"error": code, "message": text}` with the right status, never leaking stack traces, and request logging without personal data or secrets.
