import sys

content = open('api.py', 'r', encoding='utf-8').read()
old = 'from routers.auth import router as auth_router\napp.include_router(auth_router)\n'
new = (
    'from routers.auth import router as auth_router\n'
    'app.include_router(auth_router)\n'
    '\n'
    '# OIDC Discovery + JWKS (RSA public key for RS256 token verification)\n'
    'try:\n'
    '    from routers.jwks import router as jwks_router\n'
    '    app.include_router(jwks_router)\n'
    '    logger.info("JWKS/OIDC discovery endpoint active: /.well-known/jwks.json")\n'
    'except Exception as _jwks_exc:\n'
    '    logger.warning("JWKS router failed to load: %s", _jwks_exc)\n'
)
if old not in content:
    print('NOT FOUND')
    sys.exit(1)
content = content.replace(old, new, 1)
open('api.py', 'w', encoding='utf-8').write(content)
print('DONE')
