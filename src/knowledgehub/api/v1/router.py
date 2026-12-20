"""Version 1 API router."""

from fastapi import APIRouter

from knowledgehub.api.v1.endpoints import auth, documents, organizations, workspaces

router = APIRouter()
router.include_router(auth.router, prefix="/auth", tags=["authentication"])
router.include_router(organizations.router, prefix="/organizations", tags=["organizations"])
router.include_router(workspaces.router, prefix="/workspaces", tags=["workspaces"])
router.include_router(documents.router, tags=["documents"])
