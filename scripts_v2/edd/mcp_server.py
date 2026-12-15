"""ALForce Supervisor MCP Server (streamable-http)."""

from pathlib import Path
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer

from orch.signals import DEFAULT_ADDRESS, DEFAULT_NAMESPACE, DEFAULT_TASK_QUEUE

from . import supervisor_api


def create_mcp_server(
    root: Path,
    *,
    db_path: Path | str | None = None,
    address: str = DEFAULT_ADDRESS,
    namespace: str = DEFAULT_NAMESPACE,
    task_queue: str = DEFAULT_TASK_QUEUE,
    mcp_host: str = supervisor_api.DEFAULT_MCP_HOST,
    mcp_port: int = supervisor_api.DEFAULT_MCP_PORT,
) -> MCPServer:
    """Create the ALForce Supervisor ``MCPServer`` exposing 11 tools."""
    eff_root = root.resolve()
    server = MCPServer(
        name='alforce-supervisor',
        instructions=(
            'ALForce Supervisor MCP server for inspecting health, persistent alerts, '
            'workflows, agent traces/usage, productivity, incident evidence, and '
            'cooperatively stopping or aborting workflows.'
        ),
    )

    @server.tool()
    def get_health() -> dict[str, Any]:
        """Get Temporal, worker, monitor, MCP, DB, heartbeat, and alert health."""
        return supervisor_api.get_health(
            eff_root,
            db_path=db_path,
            address=address,
            mcp_host=mcp_host,
            mcp_port=mcp_port,
        )

    @server.tool()
    def get_alerts(
        status: str = 'active',
        severity: Optional[str] = None,
        corpus: Optional[str] = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """List alerts from state.db (status: active, open, acked, resolved, or all)."""
        return supervisor_api.get_alerts(
            eff_root,
            db_path=db_path,
            status=status,
            severity=severity,
            corpus=corpus,
            limit=limit,
        )

    @server.tool()
    def get_workflow_status(
        workflow_id: Optional[str] = None,
        corpus: Optional[str] = None,
    ) -> dict[str, Any]:
        """Inspect running Temporal workflows alongside state.db units, corpora, and todo."""
        return supervisor_api.get_workflow_status(
            eff_root,
            db_path=db_path,
            workflow_id=workflow_id,
            corpus=corpus,
            address=address,
        )

    @server.tool()
    def get_agent_trace(
        unit_key: Optional[str] = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        """Get recent agent.tool_call events and latest heartbeat for a unit."""
        return supervisor_api.get_agent_trace(
            eff_root,
            db_path=db_path,
            unit_key=unit_key,
            limit=limit,
        )

    @server.tool()
    def get_agent_usage(
        corpus: Optional[str] = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Get latest and per-unit agent.usage token/cost records."""
        return supervisor_api.get_agent_usage(
            eff_root,
            db_path=db_path,
            corpus=corpus,
            limit=limit,
        )

    @server.tool()
    def get_productivity(
        corpus: Optional[str] = None,
        hours: float = 24.0,
    ) -> dict[str, Any]:
        """Get gap/fix commits, unit outcomes, corpus progress, and todo summary."""
        return supervisor_api.get_productivity(
            eff_root,
            db_path=db_path,
            corpus=corpus,
            hours=hours,
        )

    @server.tool()
    def get_incident_evidence(
        alert_id: Optional[int] = None,
        workflow_id: Optional[str] = None,
        unit_key: Optional[str] = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Gather alert details, matching units, events, git state, and daemon audit."""
        return supervisor_api.get_incident_evidence(
            eff_root,
            db_path=db_path,
            alert_id=alert_id,
            workflow_id=workflow_id,
            unit_key=unit_key,
            limit=limit,
        )

    @server.tool()
    def ack_alert(alert_id: int, note: str = '') -> dict[str, Any]:
        """Acknowledge an open alert and optionally attach a supervisor note."""
        return supervisor_api.ack_alert(
            eff_root,
            db_path=db_path,
            alert_id=alert_id,
            note=note,
        )

    @server.tool()
    def resolve_alert(alert_id: int, resolution: str = '') -> dict[str, Any]:
        """Resolve an alert in state.db with an optional resolution message."""
        return supervisor_api.resolve_alert(
            eff_root,
            db_path=db_path,
            alert_id=alert_id,
            resolution=resolution,
        )

    @server.tool()
    async def stop_workflow(
        workflow_id: Optional[str] = None,
        all_running: bool = False,
        reason: str = '',
    ) -> dict[str, Any]:
        """Cooperatively request workflow stop at the next clean boundary."""
        return await supervisor_api.stop_workflow(
            eff_root,
            db_path=db_path,
            workflow_id=workflow_id,
            all_running=all_running,
            reason=reason,
            address=address,
            namespace=namespace,
            task_queue=task_queue,
        )

    @server.tool()
    async def abort_workflow(
        workflow_id: Optional[str] = None,
        all_running: bool = False,
        reason: str = '',
    ) -> dict[str, Any]:
        """Abort a workflow and cancel its active unit."""
        return await supervisor_api.abort_workflow(
            eff_root,
            db_path=db_path,
            workflow_id=workflow_id,
            all_running=all_running,
            reason=reason,
            address=address,
            namespace=namespace,
            task_queue=task_queue,
        )

    return server


def run_mcp_server(
    *,
    root: Path,
    db_path: Path | str | None = None,
    address: str = DEFAULT_ADDRESS,
    namespace: str = DEFAULT_NAMESPACE,
    task_queue: str = DEFAULT_TASK_QUEUE,
    host: str = supervisor_api.DEFAULT_MCP_HOST,
    port: int = supervisor_api.DEFAULT_MCP_PORT,
    path: str = supervisor_api.DEFAULT_MCP_PATH,
) -> int:
    """Run the Supervisor MCP server over ``streamable-http``."""
    server = create_mcp_server(
        root,
        db_path=db_path,
        address=address,
        namespace=namespace,
        task_queue=task_queue,
        mcp_host=host,
        mcp_port=port,
    )
    server.run(
        transport='streamable-http',
        host=host,
        port=int(port),
        streamable_http_path=path,
    )
    return 0
