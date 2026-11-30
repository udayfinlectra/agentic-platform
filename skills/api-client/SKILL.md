# Skill: api-client

Write the API client `<layout.code><layout.files.api_client>` (the folders and file names in `task_context.layout`; `api.js` when it gives no name): small `fetch` wrappers, one per endpoint the screens use, with the exact path and method from the API contract (substitute path parameters), JSON bodies, `credentials: "same-origin"`, and errors thrown with the server message. Call no URL that is not in the API contract.
