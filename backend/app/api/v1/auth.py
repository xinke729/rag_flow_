from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import settings
from app.core.security import create_access_token, decode_access_token
from app.schemas.auth import CurrentUser, LoginRequest, MessageResponse, TokenResponse

router = APIRouter(tags=["auth"])
bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CurrentUser:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="缺少认证凭证"
        )
    try:
        payload = decode_access_token(credentials.credentials)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="无效或过期的令牌"
        )
    username = payload.get("sub")
    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="无效令牌"
        )
    return CurrentUser(username=username, role=payload.get("role", "user"))


@router.post("/auth/login", response_model=TokenResponse)
def login(body: LoginRequest) -> TokenResponse:
    if body.username != settings.root_username or body.password != settings.root_password:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误"
        )
    token = create_access_token(subject=body.username, role="admin")
    return TokenResponse(
        access_token=token, user=CurrentUser(username=body.username, role="admin")
    )


@router.post("/auth/logout", response_model=MessageResponse)
def logout() -> MessageResponse:
    return MessageResponse(message="已退出登录")


@router.get("/users/me", response_model=CurrentUser)
def read_me(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    return current_user