"""Connect original Shorts projects to the app's existing private workspace."""
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool


def install(app, store):
    from studio import ctx

    @app.get('/api/shortlist/projects')
    def projects():
        return {'projects': store.list_workspace_projects(ctx.uid())}

    @app.post('/api/shortlist/projects')
    async def import_projects(request: Request):
        body = await request.body()
        if len(body) > 65536:
            raise HTTPException(413, 'Project import is too large.')
        try:
            import json
            value = json.loads(body)
            if not isinstance(value, dict):
                raise ValueError('Invalid import.')
            await run_in_threadpool(store.attach_workspace_projects, ctx.uid(), value.get('projects'))
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {'ok': True}
