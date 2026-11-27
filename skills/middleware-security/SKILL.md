# Skill: middleware-security

Implement authentication and authorization in the middleware component path: a signed, HttpOnly, SameSite=Lax session cookie (secret from the `SESSION_SECRET` environment variable) and FastAPI dependencies `require_user` and `require_role(role)` raising 401/403. Apply every mitigation the threat model assigns to this component.
