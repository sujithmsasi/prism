"""FastAPI app. Thin: every route calls prism.core (catalog, modelling, ...) and nothing else."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from pydantic import ValidationError

from prism.core import aws_profiles, catalog, model_agent, modelling, navigation, onboard, settings_store
from prism.core.config import Settings, load_settings
from prism.core.lifecycle import LifecycleError
from prism.core.spec_io import json_schema


class RunRequest(BaseModel):
    sample: str | None = None  # a synthetic sample name, or "upload:<sample id>"
    force: bool = False


class OnboardRequest(BaseModel):
    domain: str
    system: str
    object: str
    sample_id: str
    use_ai: bool = False


class SpecPreviewRequest(BaseModel):
    spec: dict[str, Any]
    compare_to: str | None = None  # "<domain>/<object>" of the published spec to label the change against


class DraftStart(BaseModel):
    source_event: str | None = None


class DraftSave(BaseModel):
    spec: dict[str, Any]


class DraftApprove(BaseModel):
    confirm_breaking: bool = False


class LLMSettingsSave(BaseModel):
    values: dict[str, Any]


class ApiKeySave(BaseModel):
    api_key: str | None = None  # empty clears it; never returned


class LLMTest(BaseModel):
    values: dict[str, Any] | None = None  # unsaved form values to test before saving


class SsoLogin(BaseModel):
    profile: str


class ModelBody(BaseModel):
    spec: dict[str, Any]


class ModelInputs(BaseModel):
    model: str = "new_model"
    layer: str = "base"
    inputs: list[dict[str, Any]]


class ModelAgentRequest(ModelInputs):
    skill: str
    prompt: str = ""


def _not_found(exc: catalog.NotFound) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


def create_app(settings: Settings | None = None, web_dist: Path | None = None) -> FastAPI:
    settings = settings or load_settings()
    app = FastAPI(title="PRISM", version="0.1.0")

    def obj(domain: str, name: str):
        try:
            return catalog.load_object(settings, domain, name)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/health")
    def health() -> dict[str, str]:
        with catalog.engine_session(settings) as engine:
            return {"status": "ok", "engine": engine.name}

    @app.get("/api/domains")
    def domains() -> list[dict[str, Any]]:
        return catalog.list_domains(settings)

    @app.get("/api/domains/{domain}")
    def domain(domain: str) -> dict[str, Any]:
        try:
            return catalog.domain_overview(settings, domain)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/domains/{domain}/page")
    def domain_page(domain: str) -> dict[str, Any]:
        try:
            return navigation.domain_page(settings, domain)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/domains/{domain}/sidebar")
    def domain_sidebar(domain: str) -> dict[str, Any]:
        try:
            return navigation.sidebar(settings, domain)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/domains/{domain}/systems/{system}")
    def source_system(domain: str, system: str) -> dict[str, Any]:
        try:
            return navigation.source_system_page(settings, domain, system)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/search")
    def search(q: str = "", limit: int = navigation.SEARCH_LIMIT) -> list[dict[str, Any]]:
        return navigation.search(settings, q, max(1, min(limit, 100)))

    def settings_call(request: Request, fn, *args, write: bool = True) -> dict[str, Any]:
        if write and not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="Settings can only be changed from this machine")
        try:
            return fn(settings, *args)
        except settings_store.SettingsLocked as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except settings_store.SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/settings/llm")
    def llm_settings() -> dict[str, Any]:
        return settings_store.llm_view(settings)

    @app.put("/api/settings/llm")
    def save_llm_settings(request: Request, req: LLMSettingsSave) -> dict[str, Any]:
        return settings_call(request, settings_store.save_llm, req.values)

    @app.delete("/api/settings/llm/{field}")
    def reset_llm_setting(request: Request, field: str) -> dict[str, Any]:
        return settings_call(request, settings_store.reset_field, field)

    @app.put("/api/settings/llm/api-key")
    def save_api_key(request: Request, req: ApiKeySave) -> dict[str, Any]:
        return settings_call(request, settings_store.set_api_key, req.api_key)

    @app.get("/api/settings/llm/status")
    def llm_status() -> dict[str, Any]:
        return settings_store.connection_status(settings)

    @app.post("/api/settings/llm/test")
    def test_llm(request: Request, req: LLMTest) -> dict[str, Any]:
        return settings_call(request, settings_store.run_connection_test, req.values)

    @app.get("/api/settings/llm/aws-profiles")
    def aws_profile_list() -> dict[str, Any]:
        return {"profiles": aws_profiles.list_profiles(), "aws_cli": aws_profiles.aws_cli() is not None,
                "install_url": aws_profiles.AWS_CLI_INSTALL}

    @app.post("/api/settings/llm/sso-login")
    def sso_login(request: Request, req: SsoLogin) -> dict[str, Any]:
        if not settings_store.is_local_client(request.client.host if request.client else None):
            raise HTTPException(status_code=403, detail="SSO sign-in can only start from this machine")
        if aws_profiles.get_profile(req.profile) is None:
            raise HTTPException(status_code=404, detail=f"AWS profile {req.profile!r} not found")
        return aws_profiles.start_sso_login(req.profile)

    @app.get("/api/settings/llm/sso-login/{job_id}")
    def sso_login_job(job_id: str) -> dict[str, Any]:
        try:
            return aws_profiles.sso_login_job(job_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/objects/{domain}/{name}")
    def object_detail(domain: str, name: str) -> dict[str, Any]:
        try:
            return catalog.object_detail(settings, domain, name)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    @app.get("/api/objects/{domain}/{name}/runs")
    def runs(domain: str, name: str) -> list[dict[str, Any]]:
        return catalog.runs_for(settings, obj(domain, name))

    @app.post("/api/objects/{domain}/{name}/runs")
    def run_now(domain: str, name: str, req: RunRequest) -> dict[str, Any]:
        spec = obj(domain, name)
        try:
            results = catalog.run_object(settings, spec, sample=req.sample, force=req.force)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValueError as exc:  # file name does not match the spec's pattern
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"results": results, "summary": catalog.object_summary(settings, spec)}

    @app.get("/api/objects/{domain}/{name}/schema-events")
    def schema_events(domain: str, name: str) -> list[dict[str, Any]]:
        return catalog.schema_events_for(settings, obj(domain, name))

    @app.get("/api/objects/{domain}/{name}/schema-events/{batch_id}/draft")
    def schema_event_draft(domain: str, name: str, batch_id: str) -> dict[str, Any]:
        spec = obj(domain, name)
        event = next((e for e in catalog.schema_events_for(settings, spec) if e.get("batch_id") == batch_id), None)
        if event is None:
            raise HTTPException(status_code=404, detail=f"schema event {batch_id!r} not found")
        return {"spec": catalog.draft_from_schema_event(settings, spec, event), "event": event}

    @app.get("/api/objects/{domain}/{name}/data")
    def data(domain: str, name: str, layer: str = "base", limit: int = catalog.PREVIEW_LIMIT) -> dict[str, Any]:
        try:
            return catalog.preview(settings, obj(domain, name), layer, limit)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc

    def lifecycle_call(fn, *args, **kwargs) -> dict[str, Any]:
        try:
            return fn(settings, *args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except LifecycleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/objects/{domain}/{name}/drafts")
    def start_draft(domain: str, name: str, req: DraftStart) -> dict[str, Any]:
        draft = lifecycle_call(catalog.start_draft, domain, name, req.source_event)
        return lifecycle_call(catalog.get_draft, draft["id"])

    @app.get("/api/drafts/{draft_id}")
    def get_draft(draft_id: str) -> dict[str, Any]:
        return lifecycle_call(catalog.get_draft, draft_id)

    @app.put("/api/drafts/{draft_id}")
    def save_draft(draft_id: str, req: DraftSave) -> dict[str, Any]:
        return lifecycle_call(catalog.save_draft, draft_id, req.spec)

    @app.post("/api/drafts/{draft_id}/approve")
    def approve_draft(draft_id: str, req: DraftApprove) -> dict[str, Any]:
        return lifecycle_call(catalog.approve_draft, draft_id, req.confirm_breaking)

    @app.post("/api/drafts/{draft_id}/publish")
    def publish_draft(draft_id: str) -> dict[str, Any]:
        return lifecycle_call(catalog.publish_draft, draft_id)

    @app.delete("/api/drafts/{draft_id}")
    def discard_draft(draft_id: str) -> dict[str, Any]:
        return lifecycle_call(catalog.discard_draft, draft_id)

    @app.get("/api/objects/{domain}/{name}/run-options")
    def run_options(domain: str, name: str) -> list[dict[str, str]]:
        return catalog.run_options(settings, obj(domain, name))

    @app.post("/api/samples/upload")
    async def upload_sample(request: Request, filename: str) -> dict[str, Any]:
        try:
            return onboard.save_sample(settings, filename, await request.body())
        except onboard.SampleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/samples/synthetic")
    def synthetic_samples() -> list[dict[str, str]]:
        return [{"name": k, "description": v} for k, v in onboard.SYNTHETIC_SAMPLES.items()]

    @app.post("/api/samples/synthetic/{name}")
    def synthetic_sample(name: str) -> dict[str, Any]:
        try:
            return onboard.synthetic_sample(settings, name)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/samples/{sample_id}/profile")
    def profile(sample_id: str) -> dict[str, Any]:
        try:
            return catalog.profile_sample(settings, sample_id)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except onboard.SampleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/onboard/suggest")
    def onboard_suggest(domain: str, system: str, sample_id: str) -> dict[str, str]:
        return lifecycle_call(catalog.onboard_suggestions, domain, sample_id, system)

    @app.post("/api/onboard")
    def onboard_start(req: OnboardRequest) -> dict[str, Any]:
        try:
            draft = lifecycle_call(catalog.onboard_draft, req.domain, req.system, req.object, req.sample_id,
                                   use_ai=req.use_ai)
        except onboard.SampleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return lifecycle_call(catalog.get_draft, draft["id"])

    @app.get("/api/ai/status")
    def ai_status() -> dict[str, Any]:
        return catalog.ai_status(settings)

    @app.get("/api/samples")
    def samples() -> list[dict[str, str]]:
        return [{"name": k, "description": v} for k, v in catalog.SAMPLES.items()]

    @app.post("/api/spec/preview")
    def spec_preview(req: SpecPreviewRequest) -> dict[str, Any]:
        published = None
        if req.compare_to:
            domain, _, name = req.compare_to.partition("/")
            published = obj(domain, name)
        return catalog.preview_spec(req.spec, published)

    @app.get("/api/spec-schema")
    def spec_schema() -> dict[str, Any]:
        return json_schema()

    # Models: base and master built from several objects (D44 to D46) -----------------------------
    def model_call(fn, *args, **kwargs) -> Any:
        try:
            return fn(*args, **kwargs)
        except catalog.NotFound as exc:
            raise _not_found(exc) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=modelling.validation_errors(exc)) from exc
        except modelling.ModelError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/model-skills")
    def model_skills() -> list[dict[str, Any]]:
        return model_agent.list_skills()

    @app.get("/api/domains/{domain}/models")
    def models(domain: str) -> list[dict[str, Any]]:
        return model_call(modelling.list_models, settings, domain)

    @app.get("/api/domains/{domain}/model-inputs")
    def model_inputs(domain: str) -> dict[str, Any]:
        return model_call(modelling.input_catalog, settings, domain)

    @app.post("/api/domains/{domain}/models/suggest")
    def model_suggest(domain: str, req: ModelInputs) -> dict[str, Any]:
        return model_call(modelling.suggest, settings, domain, req.model, req.layer, req.inputs)

    @app.post("/api/domains/{domain}/models/agent")
    def model_agent_draft(domain: str, req: ModelAgentRequest) -> dict[str, Any]:
        return model_call(model_agent.agent_draft, settings, domain, req.model, req.layer, req.inputs,
                          req.skill, req.prompt)

    @app.post("/api/domains/{domain}/models/preview")
    def model_preview(domain: str, req: ModelBody) -> dict[str, Any]:
        return model_call(modelling.preview, settings, domain, req.spec)

    @app.get("/api/domains/{domain}/models/{model}")
    def model_detail(domain: str, model: str) -> dict[str, Any]:
        return model_call(modelling.model_detail, settings, domain, model)

    @app.put("/api/domains/{domain}/models/{model}")
    def model_save(domain: str, model: str, req: ModelBody) -> dict[str, Any]:
        return model_call(modelling.save_model, settings, domain, {**req.spec, "model": model})

    @app.post("/api/domains/{domain}/models/{model}/publish")
    def model_publish(domain: str, model: str) -> dict[str, Any]:
        return model_call(modelling.publish_model, settings, domain, model)

    @app.delete("/api/domains/{domain}/models/{model}/draft")
    def model_discard(domain: str, model: str) -> dict[str, Any]:
        return {"detail": model_call(modelling.discard_draft, settings, domain, model)}

    @app.post("/api/domains/{domain}/models/{model}/run")
    def model_run(domain: str, model: str) -> dict[str, Any]:
        return model_call(modelling.run_model, settings, domain, model)

    @app.get("/api/domains/{domain}/models/{model}/data")
    def model_data(domain: str, model: str) -> dict[str, Any]:
        return model_call(modelling.model_data, settings, domain, model)

    @app.post("/api/local/reset")
    def reset() -> dict[str, str]:
        try:
            catalog.reset_local_data(settings)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"status": "reset"}

    dist = web_dist or settings.root / "web" / "dist"
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            if path.startswith("api/"):
                raise HTTPException(status_code=404, detail="not found")
            return FileResponse(dist / "index.html")

    return app
