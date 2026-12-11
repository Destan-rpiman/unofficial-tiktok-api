"""Unofficial TikTok direct messaging; no OpenClaw dependency."""
from .dm_http import DMClient, DMError, Conversation

__all__ = ['DMClient', 'DMError', 'Conversation']
