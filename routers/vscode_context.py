"""
VS Code Extension API routes for workspace context and file analysis.
"""
import logging
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from services.auth_service import get_current_user_required as get_current_user
from services.embedding_service import EmbeddingService
from services.semantic_cache import SemanticCacheService
from shared_state import get_embedding_service, get_semantic_cache_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/vscode", tags=["vscode"])


class WorkspaceFile(BaseModel):
    path: str
    name: str
    size: int


class WorkspaceContextResponse(BaseModel):
    files: List[WorkspaceFile]
    total_files: int


class FileAnalysisRequest(BaseModel):
    files: List[str]
    query: str


class FileAnalysisResponse(BaseModel):
    files: List[dict]  # [{path, relevance_score}]


class EmbeddingsCacheRequest(BaseModel):
    query: str
    workspace_files: Optional[List[str]] = None


class EmbeddingsCacheResponse(BaseModel):
    cached: bool
    result: Optional[dict] = None


@router.get("/workspace-context", response_model=WorkspaceContextResponse)
async def get_workspace_context(
    current_user: dict = Depends(get_current_user),
):
    """
    Get workspace file structure.
    In a real implementation, this would list files from the user's workspace.
    For now, returns empty list (client sends files).
    """
    try:
        return WorkspaceContextResponse(files=[], total_files=0)
    except Exception as e:
        logger.error(f"Error getting workspace context: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get workspace context",
        )


@router.post("/files/analyze", response_model=FileAnalysisResponse)
async def analyze_files(
    request: FileAnalysisRequest,
    embedding_service: EmbeddingService = Depends(get_embedding_service),
        current_user: str = Depends(get_current_user),
):
    """
    Analyze workspace files for semantic similarity to query.
    Returns relevance scores for each file.
    """
    try:
        # Get query embedding
        query_embedding = await embedding_service.get_embedding(request.query)

        # Score each file
        scored_files = []
        for file_path in request.files:
            # For now, compute embeddings for file paths
            # In production, would read file content and embed it
            file_embedding = await embedding_service.get_embedding(file_path)

            # Compute cosine similarity
            similarity = embedding_service.cosine_similarity(query_embedding, file_embedding)
            scored_files.append({
                "path": file_path,
                "relevance_score": similarity,
            })

        # Sort by relevance (descending)
        scored_files.sort(key=lambda x: x["relevance_score"], reverse=True)

        return FileAnalysisResponse(files=scored_files)

    except Exception as e:
        logger.error(f"Error analyzing files: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to analyze files",
        )


@router.post("/embeddings/cache", response_model=EmbeddingsCacheResponse)
async def check_embeddings_cache(
    request: EmbeddingsCacheRequest,
    embedding_service: EmbeddingService = Depends(get_embedding_service),
    semantic_cache: SemanticCacheService = Depends(get_semantic_cache_service),
    current_user: str = Depends(get_current_user),
):
    """
    Check semantic cache for similar query.
    Returns cached response if cosine similarity >= 0.95.
    """
    try:
        user_id = current_user

        # Check cache
        cached_result = await semantic_cache.find_similar_query(
            user_id=user_id,
            query=request.query,
            threshold=0.95,
            embedding_service=embedding_service,
        )

        if cached_result:
            return EmbeddingsCacheResponse(
                cached=True,
                result=cached_result,
            )

        return EmbeddingsCacheResponse(cached=False)

    except Exception as e:
        logger.error(f"Error checking embeddings cache: {e}")
        # Fail open on cache errors
        return EmbeddingsCacheResponse(cached=False)
