"""Serialised instrument access (CommunicationManager) and connection lifecycle (ConnectionManager).
Discovery and the VISA backend follow in Phase 3."""
from oscilloscope.communication.comms_manager import CommunicationManager
from oscilloscope.communication.connection_manager import ConnectionManager, ConnectionState, ReconnectPolicy

__all__ = ["CommunicationManager", "ConnectionManager", "ConnectionState", "ReconnectPolicy"]
