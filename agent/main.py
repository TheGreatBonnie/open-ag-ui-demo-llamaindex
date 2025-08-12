# Import necessary libraries for FastAPI web server and async operations
from fastapi import FastAPI
from fastapi.responses import StreamingResponse  # For streaming real-time responses to client
import uuid  # For generating unique identifiers
from typing import Any  # Type hints for flexible data types
import os  # Environment variable access
import uvicorn  # ASGI server for running the FastAPI application
import asyncio  # Asynchronous programming support

# Import AG UI core components for event-driven agent communication
from ag_ui.core import (
    RunAgentInput,          # Input schema for agent runs
    StateSnapshotEvent,     # Event for sharing current state
    EventType,              # Enumeration of all event types
    RunStartedEvent,        # Event emitted when agent run begins
    RunFinishedEvent,       # Event emitted when agent run completes
    TextMessageStartEvent,  # Event emitted when text message begins
    TextMessageEndEvent,    # Event emitted when text message ends
    TextMessageContentEvent, # Event containing text message content chunks
    ToolCallStartEvent,     # Event emitted when tool call begins
    ToolCallEndEvent,       # Event emitted when tool call completes
    ToolCallArgsEvent,      # Event containing tool call arguments
    StateDeltaEvent,        # Event for incremental state updates
)

# Import encoder for converting events to streamable format
from ag_ui.encoder import EventEncoder

# Import CopilotKit state management
from copilotkit import CopilotKitState
from typing import List

# Import the stock analysis agent workflow
from stock_analysis import FuncationCallingAgent

# Create FastAPI application instance
app = FastAPI()


class AgentState(CopilotKitState):
    """
    Agent state management class that extends CopilotKitState.
    
    This class defines the complete state structure for the stock analysis agent,
    managing all data that needs to persist across the workflow steps and
    be shared with the frontend UI.
    """

    # Available tools/functions the agent can call
    tools: list
    
    # Conversation history between user and assistant
    messages: list
    
    # Historical stock price data fetched from Yahoo Finance
    be_stock_data: Any
    
    # Investment parameters extracted from user query (tickers, amounts, dates, etc.)
    be_arguments: dict
    
    # Total cash available for investments
    available_cash: int
    
    # Complete investment analysis results including returns, holdings, performance data
    investment_summary: dict
    
    # Log of tool execution progress for UI display
    tool_logs: list


@app.post("/llamaindex-agent")
async def llama_index_agent(input_data: RunAgentInput):
    """
    Main API endpoint for running the stock analysis agent.
    
    This endpoint handles incoming requests to analyze stock investments,
    manages the agent workflow execution, and streams real-time events
    back to the client for live progress updates.
    
    Args:
        input_data: RunAgentInput containing user message, state, tools, and metadata
        
    Returns:
        StreamingResponse: Real-time event stream of agent execution progress
    """
    try:
        # Step 1: Define the async event generator function
        # This function orchestrates the entire agent execution and event streaming
        async def event_generator():
            # Step 2: Initialize event handling infrastructure
            encoder = EventEncoder()  # Converts events to streamable format
            event_queue = asyncio.Queue()  # Queue for managing events between agent and API

            # Step 3: Define event emission function for agent callbacks
            def emit_event(event):
                """Callback function for agent to emit events to the stream"""
                event_queue.put_nowait(event)

            # Step 4: Generate unique message ID for tracking
            message_id = str(uuid.uuid4())

            # Step 5: Emit run started event to notify client
            yield encoder.encode(
                RunStartedEvent(
                    type=EventType.RUN_STARTED,
                    thread_id=input_data.thread_id,  # Conversation thread identifier
                    run_id=input_data.run_id,        # Unique run identifier
                )
            )

            # Step 6: Send initial state snapshot to client
            # This provides the frontend with current portfolio and cash state
            yield encoder.encode(
                StateSnapshotEvent(
                    type=EventType.STATE_SNAPSHOT,
                    snapshot={
                        "available_cash": input_data.state["available_cash"],
                        "investment_summary": input_data.state["investment_summary"],
                        "investment_portfolio": input_data.state["investment_portfolio"],
                        "tool_logs": [],  # Start with empty tool logs
                    },
                )
            )
            # Step 7: Initialize agent state object
            # Creates a structured state object with all necessary data for the workflow
            state = AgentState(
                tools=input_data.tools,                                    # Available function tools
                messages=input_data.messages,                              # Conversation history
                be_stock_data=None,                                        # Will be populated with stock data
                be_arguments=None,                                         # Will be populated with investment params
                available_cash=input_data.state["available_cash"],         # Cash available for investing
                investment_portfolio=input_data.state["investment_portfolio"], # Current portfolio holdings
                tool_logs=[],                                              # Progress tracking logs
            )
            
            # Step 8: Create and configure the stock analysis agent
            agent = FuncationCallingAgent(
                tools=input_data.tools,                                    # Function calling tools
                messages=input_data.messages,                              # Message history
                emit_event=emit_event,                                     # Callback for real-time events
                available_cash=input_data.state["available_cash"],         # Investment budget
                investment_portfolio=input_data.state["investment_portfolio"], # Portfolio data
            )

            # Step 9: Start the agent workflow execution asynchronously
            # The agent will run through: chat → simulation → allocation → insights
            agent_task = agent.run(input=input_data.messages[-1].content)
            
            # Step 10: Event streaming loop - relay agent events to client
            # This loop runs until the agent completes its workflow
            while True:
                try:
                    # Step 10a: Wait for events from agent (with timeout for responsiveness)
                    event = await asyncio.wait_for(event_queue.get(), timeout=0.1)
                    # Step 10b: Encode and stream the event to client
                    yield encoder.encode(event)
                except asyncio.TimeoutError:
                    # Step 10c: Check if agent workflow has completed
                    if agent_task.done():
                        break  # Exit the streaming loop

            # Step 11: Clear tool logs after workflow completion
            # Reset progress indicators since the analysis is complete
            yield encoder.encode(
                StateDeltaEvent(
                    type=EventType.STATE_DELTA,
                    delta=[{"op": "replace", "path": "/tool_logs", "value": []}],
                )
            )
            
            # Step 12: Process and stream the final agent response
            # Check the type of response (tool call vs text message)
            if agent_task.result()[-1].role == "assistant":
                if agent_task.result()[-1].tool_calls:
                    # Step 12a: Handle tool call response (e.g., chart rendering request)
                    # This occurs when the agent wants to display charts/tables
                    
                    # Step 12a-i: Signal start of tool call
                    yield encoder.encode(
                        ToolCallStartEvent(
                            type=EventType.TOOL_CALL_START,
                            tool_call_id=agent_task.result()[-1].tool_calls[0].id,
                            toolCallName=agent_task.result()[-1].tool_calls[0].function.name,
                        )
                    )

                    # Step 12a-ii: Stream tool call arguments (investment data + insights)
                    yield encoder.encode(
                        ToolCallArgsEvent(
                            type=EventType.TOOL_CALL_ARGS,
                            tool_call_id=agent_task.result()[-1].tool_calls[0].id,
                            delta=agent_task.result()[-1].tool_calls[0].function.arguments,
                        )
                    )

                    # Step 12a-iii: Signal end of tool call
                    yield encoder.encode(
                        ToolCallEndEvent(
                            type=EventType.TOOL_CALL_END,
                            tool_call_id=agent_task.result()[-1].tool_calls[0].id,
                        )
                    )
                else:
                    # Step 12b: Handle text message response
                    # This occurs when the agent provides a direct text response
                    
                    # Step 12b-i: Signal start of text message
                    yield encoder.encode(
                        TextMessageStartEvent(
                            type=EventType.TEXT_MESSAGE_START,
                            message_id=message_id,
                            role="assistant",
                        )
                    )

                    # Step 12b-ii: Stream message content with chunking for smooth display
                    if agent_task.result()[-1].content:
                        content = agent_task.result()[-1].content
                        
                        # Step 12b-ii-1: Split content into chunks for streaming effect
                        n_parts = 100  # Number of chunks for smooth streaming
                        part_length = max(1, len(content) // n_parts)
                        parts = [
                            content[i : i + part_length]
                            for i in range(0, len(content), part_length)
                        ]
                        
                        # Step 12b-ii-2: Handle rounding issues by merging excess parts
                        if len(parts) > n_parts:
                            parts = parts[: n_parts - 1] + [
                                "".join(parts[n_parts - 1 :])
                            ]
                            
                        # Step 12b-ii-3: Stream each content chunk with delay for typing effect
                        for part in parts:
                            yield encoder.encode(
                                TextMessageContentEvent(
                                    type=EventType.TEXT_MESSAGE_CONTENT,
                                    message_id=message_id,
                                    delta=part,  # Chunk of the message content
                                )
                            )
                            await asyncio.sleep(0.05)  # Small delay for streaming effect
                    else:
                        # Step 12b-ii-4: Handle empty content case with error message
                        yield encoder.encode(
                            TextMessageContentEvent(
                                type=EventType.TEXT_MESSAGE_CONTENT,
                                message_id=message_id,
                                delta="Something went wrong! Please try again.",
                            )
                        )

                    # Step 12b-iii: Signal end of text message
                    yield encoder.encode(
                        TextMessageEndEvent(
                            type=EventType.TEXT_MESSAGE_END,
                            message_id=message_id,
                        )
                    )

            # Step 13: Signal completion of the agent run
            yield encoder.encode(
                RunFinishedEvent(
                    type=EventType.RUN_FINISHED,
                    thread_id=input_data.thread_id,  # Match the original thread ID
                    run_id=input_data.run_id,        # Match the original run ID
                )
            )

    except Exception as e:
        # Step 14: Handle any errors during agent execution
        print(e)  # Log the error for debugging
        # Note: In production, you might want to emit an error event to the client

    # Step 15: Return the streaming response to the client
    # The event_generator() produces a stream of server-sent events
    return StreamingResponse(event_generator(), media_type="text/event-stream")


def main():
    """
    Server startup function.
    
    Initializes and runs the FastAPI server using Uvicorn ASGI server.
    Configures the server to listen on all interfaces with auto-reload for development.
    """
    # Step 1: Get port from environment variable or use default 8000
    port = int(os.getenv("PORT", "8000"))
    
    # Step 2: Start the Uvicorn server with configuration
    uvicorn.run(
        "main:app",         # Module:app reference for the FastAPI application
        host="0.0.0.0",     # Listen on all network interfaces
        port=port,          # Port number (from environment or default)
        reload=True,        # Enable auto-reload for development (restarts on file changes)
    )


# Application entry point
if __name__ == "__main__":
    # Run the server when script is executed directly
    main()
