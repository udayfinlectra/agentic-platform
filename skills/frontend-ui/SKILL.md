# Skill: frontend-ui

Implement the screens from the UX specification in the frontend component's code folder `layout.code` (the folders and file names in `task_context.layout`): one HTML file per screen plus shared CSS/JS if useful. Semantic HTML and a label for every input (WCAG 2.2 AA). Show loading, empty and error states. Every action calls the endpoint the UX specification names, through the API client.

Do not write the API client `<layout.code><layout.files.api_client>` (`api.js` when the layout gives no name): the api-client skill owns that file (a file written twice fails the code checks). Call the endpoints through its functions.

When `task_context.brand` is given, use it: link `brand.tokens_css` (or define the same CSS variables) and use its palette and fonts, show `brand.logo` in the header and `brand.favicon` as the favicon (paths relative to the repository root; serve them the way the frontend files are served). Do not write or change the brand files.
