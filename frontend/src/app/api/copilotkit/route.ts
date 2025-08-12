// Import necessary CopilotKit components for runtime and AI integration
import {
  CopilotRuntime, // Core runtime for managing AI agents and conversations
  copilotRuntimeNextJSAppRouterEndpoint, // Next.js App Router integration helper
  OpenAIAdapter, // Adapter for OpenAI API integration
} from "@copilotkit/runtime";

// Import Next.js request handling types
import { NextRequest } from "next/server";

// Import AG UI client for external agent communication
import { HttpAgent } from "@ag-ui/client";

// Step 1: Configure the LlamaIndex agent connection
// Create HTTP agent client to communicate with the Python stock analysis service
const llamaIndexAgent = new HttpAgent({
  // Step 1a: Set agent URL from environment variable or use local development default
  // This points to the FastAPI server running the stock analysis workflow
  url:
    process.env.NEXT_PUBLIC_LLAMAINDEX_URL ||
    "http://0.0.0.0:8000/llamaindex-agent",

  // Alternative production URL (commented out for development)
  // url: "https://open-ag-ui-demo-llamaindex.onrender.com/llamaindex-agent",
});

// Step 2: Initialize OpenAI service adapter
// This adapter handles communication with OpenAI's API for language model interactions
const serviceAdapter = new OpenAIAdapter();

// Step 3: Create CopilotRuntime with agent configuration
// The runtime orchestrates conversations between the frontend and backend agents
const runtime = new CopilotRuntime({
  agents: {
    // Step 3a: Register the LlamaIndex agent for stock analysis
    // @ts-ignore - Suppress TypeScript warnings for agent type compatibility
    llamaIndexAgent: llamaIndexAgent,
  },
});

// Alternative simpler runtime configuration (commented out)
// const runtime = new CopilotRuntime()
// Step 4: Define the POST endpoint handler for CopilotKit API requests
// This endpoint receives requests from the frontend React components and routes them to agents
export const POST = async (req: NextRequest) => {
  // Step 4a: Create request handler using CopilotKit's Next.js integration
  // This configures the endpoint to work with Next.js App Router
  const { handleRequest } = copilotRuntimeNextJSAppRouterEndpoint({
    runtime, // The configured CopilotRuntime with our agents
    serviceAdapter, // OpenAI adapter for language model communication
    endpoint: "/api/copilotkit", // API endpoint path for client connections
  });

  // Step 4b: Delegate request handling to CopilotKit
  // This processes the incoming request and routes it to the appropriate agent
  // Returns streaming responses for real-time communication
  return handleRequest(req);
};
