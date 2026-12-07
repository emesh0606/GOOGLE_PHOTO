# GoogleAPI.py の GooglePhotosUploader を、パッケージ直下からインポートできるようにする
from .GoogleAPI import GooglePhotosUploader

# from GOOGLE_PHOTO import * で公開する名前
__all__ = ["GooglePhotosUploader"]
