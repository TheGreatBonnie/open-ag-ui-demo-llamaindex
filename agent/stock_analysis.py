# Import necessary libraries for AI function calling, workflow management, and financial data analysis
from llama_index.core.llms.function_calling import FunctionCallingLLM
from llama_index.core.memory import ChatMemoryBuffer
from llama_index.core.tools.types import BaseTool
from llama_index.core.workflow import (
    Context,
    Workflow,
    StartEvent,
    StopEvent,
    step,
)
from openai import OpenAI  # OpenAI client for GPT model interactions
from llama_index.core.llms import ChatMessage
from llama_index.core.tools import ToolSelection, ToolOutput
from llama_index.core.workflow import Event
from typing import Any, List, Callable
from ag_ui.core import EventType, StateDeltaEvent  # Event management for UI state updates
import uuid  # For generating unique identifiers
import asyncio  # For asynchronous operations
from dotenv import load_dotenv  # Load environment variables
import os
from prompts import system_prompt, insights_prompt  # Custom prompts for AI interactions
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage
import json  # JSON handling
from ag_ui.core.types import AssistantMessage, ToolMessage
import yfinance as yf  # Yahoo Finance API for stock data retrieval
from datetime import datetime  # Date handling

# Load environment variables from .env file (e.g., API keys)
load_dotenv()
import numpy as np  # Numerical computations
import pandas as pd  # Data manipulation and analysis


# Define custom event classes for the workflow system
# These events carry data between different steps of the stock analysis workflow

class SimulationEvent(Event):
    """Event triggered when simulation step is completed"""
    input: list[Any]


class CashAllocationEvent(Event):
    """Event triggered when cash allocation calculations are ready"""
    input: list[Any]


class InsightsEvent(Event):
    """Event triggered when insights generation step begins"""
    input: list[Any]


class FuncationCallingAgent(Workflow):
    """
    Main workflow class for stock analysis and portfolio simulation.
    This agent processes user queries, fetches stock data, performs portfolio calculations,
    and generates investment insights using AI function calling.
    """
    def __init__(
        self,
        *args: Any,
        llm: FunctionCallingLLM | None = None,
        tools: List[BaseTool] | None = None,
        messages: List[Any],  # Conversation history
        emit_event: Callable,  # Function to emit UI state updates
        available_cash: int,  # Total cash available for investment
        investment_portfolio: List[Any],  # Current portfolio holdings
        **kwargs: Any,
    ) -> None:
        """
        Initialize the stock analysis workflow agent.
        
        Args:
            messages: Chat message history
            emit_event: Function to emit UI state changes
            available_cash: Available cash for investments
            investment_portfolio: Current portfolio data
        """
        super().__init__(*args, **kwargs)
        
        # Step 1: Initialize tools and prepare system prompt
        self.tools = tools or []
        modified_messages = messages.copy()
        
        # Step 2: Inject portfolio data into system prompt
        modified_messages[0].content = system_prompt.replace(
            "{PORTFOLIO_DATA_PLACEHOLDER}", json.dumps(investment_portfolio)
        )
        
        # Step 3: Initialize instance variables
        self.tool_logs = []  # Track tool execution progress
        self.messages = modified_messages or []
        print(modified_messages[0].content)  # Debug: Show modified system prompt
        self.emit_event = emit_event  # Function to update UI state
        
        # Step 4: Initialize OpenAI client for AI interactions
        self.llm = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        self.available_cash = available_cash

    @step
    async def chat_function(self, ctx: Context, ev: StartEvent) -> SimulationEvent:
        """
        First step: Analyze user query and extract investment parameters.
        Uses AI function calling to parse ticker symbols, investment amounts, dates, etc.
        """
        # Step 1: Initialize error handling and progress tracking
        try:
            # Step 2: Create unique tool log ID for UI progress tracking
            tool_log_id = str(uuid.uuid4())
            self.tool_logs.append(
                {
                    "id": tool_log_id,
                    "message": "Analyzing user query",
                    "status": "processing",
                }
            )
            
            # Step 3: Emit UI state update to show progress to user
            self.emit_event(
                StateDeltaEvent(
                    type=EventType.STATE_DELTA,
                    delta=[
                        {
                            "op": "add",
                            "path": "/tool_logs/-",
                            "value": {
                                "message": "Analyzing user query",
                                "status": "processing",
                                "id": tool_log_id,
                            },
                        }
                    ],
                )
            )
            await asyncio.sleep(0)  # Yield control for async execution

            # Step 4: Call OpenAI GPT model with function calling to extract investment data
            response = self.llm.chat.completions.create(
                model="gpt-4.1-mini",
                messages=self.messages,
                tools=[extract_relevant_data_from_user_prompt],  # Function schema for data extraction
            )
            print(response)  # Debug: Show AI response
            
            # Step 5: Handle AI response - check if it made function calls
            if response.choices[0].finish_reason == "tool_calls":
                # Step 5a: AI wants to call the data extraction function
                tool_calls = [
                    convert_tool_call(tc)
                    for tc in response.choices[0].message.tool_calls
                ]
                
                # Step 5b: Add AI message with tool calls to conversation history
                a_message = AssistantMessage(
                    role="assistant", tool_calls=tool_calls, id=response.id
                )
                self.messages.append(a_message)
                
                # Step 5c: Update UI to show completion of analysis step
                index = len(self.tool_logs) - 1
                self.emit_event(
                    StateDeltaEvent(
                        type=EventType.STATE_DELTA,
                        delta=[
                            {
                                "op": "replace",
                                "path": f"/tool_logs/{index}/status",
                                "value": "completed",
                            }
                        ],
                    )
                )
                await asyncio.sleep(0)
                # Step 5d: Proceed to next workflow step (simulation)
                return SimulationEvent(input=self.messages)
            else:
                # Step 6: AI provided direct response without function calls
                a_message = AssistantMessage(
                    id=response.id,
                    content=response.choices[0].message.content,
                    role="assistant",
                )
                self.messages.append(a_message)
                
                # Step 6a: Update UI status and end workflow
                index = len(self.tool_logs) - 1
                self.emit_event(
                    StateDeltaEvent(
                        type=EventType.STATE_DELTA,
                        delta=[
                            {
                                "op": "replace",
                                "path": f"/tool_logs/{index}/status",
                                "value": "completed",
                            }
                        ],
                    )
                )
                await asyncio.sleep(0)
                return StopEvent(result=self.messages)
        except Exception as e:
            # Step 7: Handle any errors in the chat analysis step
            print(e)
            return StopEvent(
                result={"response": "Error in chat function", "sources": []}
            )

    @step
    async def simulation_function(
        self, ctx: Context, ev: SimulationEvent
    ) -> CashAllocationEvent | StopEvent:
        """
        Second step: Fetch historical stock data for the specified tickers and time period.
        Downloads stock prices using Yahoo Finance API.
        """
        # Step 1: Initialize progress tracking for stock data gathering
        tool_log_id = str(uuid.uuid4())
        self.tool_logs.append(
            {
                "id": tool_log_id,
                "message": "Gathering stock data",
                "status": "processing",
            }
        )
        
        # Step 2: Update UI to show data gathering progress
        self.emit_event(
            StateDeltaEvent(
                type=EventType.STATE_DELTA,
                delta=[
                    {
                        "op": "add",
                        "path": "/tool_logs/-",
                        "value": {
                            "message": "Gathering stock data",
                            "status": "processing",
                            "id": tool_log_id,
                        },
                    }
                ],
            )
        )
        await asyncio.sleep(0)

        # Step 3: Extract investment parameters from the AI's function call
        arguments = json.loads(self.messages[-1].tool_calls[0].function.arguments)
        
        # Step 4: Create investment portfolio structure for UI display
        self.investment_portfolio = json.dumps(
            [
                {
                    "ticker": ticker,
                    "amount": arguments["amount_of_dollars_to_be_invested"][index],
                }
                for index, ticker in enumerate(arguments["ticker_symbols"])
            ]
        )
        
        # Step 5: Update UI with the investment portfolio structure
        self.emit_event(
            StateDeltaEvent(
                type=EventType.STATE_DELTA,
                delta=[
                    {
                        "op": "replace",
                        "path": f"/investment_portfolio",
                        "value": json.loads(self.investment_portfolio),
                    }
                ],
            )
        )
        await asyncio.sleep(2)  # Brief pause for UI update
        
        # Step 6: Prepare data fetching parameters
        tickers = arguments["ticker_symbols"]
        investment_date = arguments["investment_date"]
        current_year = datetime.now().year
        
        # Step 7: Validate and adjust investment date (max 4 years back for data availability)
        if current_year - int(investment_date[:4]) > 4:
            print("investment date is more than 4 years ago")
            investment_date = f"{current_year - 4}-01-01"  # Limit to 4 years max
            
        # Step 8: Determine the appropriate history period for data fetching
        if current_year - int(investment_date[:4]) == 0:
            history_period = "1y"  # Current year: use 1 year period
        else:
            history_period = f"{current_year - int(investment_date[:4])}y"  # Multi-year period

        # Step 9: Fetch historical stock data from Yahoo Finance
        data = yf.download(
            tickers,                                        # Stock symbols to fetch
            period=history_period,                          # Time period
            interval="3mo",                                 # Quarterly data points
            start=investment_date,                          # Start date
            end=datetime.today().strftime("%Y-%m-%d"),      # End date (today)
        )
        
        # Step 10: Store the closing prices data and arguments for next step
        self.be_stock_data = data["Close"]  # Extract closing prices only
        self.be_arguments = arguments       # Store for cash allocation step
        
        # Step 11: Update UI to show completion of data gathering
        index = len(self.tool_logs) - 1
        self.emit_event(
            StateDeltaEvent(
                type=EventType.STATE_DELTA,
                delta=[
                    {
                        "op": "replace",
                        "path": f"/tool_logs/{index}/status",
                        "value": "completed",
                    }
                ],
            )
        )
        await asyncio.sleep(0)
        
        # Step 12: Proceed to cash allocation step
        return CashAllocationEvent(input=self.messages)

    @step
    async def cash_allocation_function(
        self, ctx: Context, ev: CashAllocationEvent
    ) -> InsightsEvent:
        """
        Third step: Perform portfolio simulation and cash allocation calculations.
        Simulates investment strategy (single shot or DCA) and calculates returns.
        """
        # Step 1: Initialize progress tracking for cash allocation
        tool_log_id = str(uuid.uuid4())
        self.tool_logs.append(
            {
                "id": tool_log_id,
                "message": "Allocating cash",
                "status": "processing",
            }
        )
        
        # Step 2: Update UI to show allocation progress
        self.emit_event(
            StateDeltaEvent(
                type=EventType.STATE_DELTA,
                delta=[
                    {
                        "op": "add",
                        "path": "/tool_logs/-",
                        "value": {
                            "message": "Allocating cash",
                            "status": "processing",
                            "id": tool_log_id,
                        },
                    }
                ],
            )
        )
        await asyncio.sleep(0)

        # Step 3: Extract data from previous steps
        stock_data = self.be_stock_data  # DataFrame: index=date, columns=tickers
        args = self.be_arguments         # Investment parameters from AI extraction
        tickers = args["ticker_symbols"]
        investment_date = args["investment_date"]
        amounts = args["amount_of_dollars_to_be_invested"]  # list, one per ticker
        interval = args.get("interval_of_investment", "single_shot")

        # Step 4: Initialize cash and portfolio tracking variables
        # Use available_cash as total wallet cash, or sum of amounts if not available
        if self.available_cash is not None:
            total_cash = self.available_cash
        else:
            total_cash = sum(amounts)
            
        # Step 5: Initialize holdings and logging structures
        holdings = {ticker: 0.0 for ticker in tickers}  # Shares owned per ticker
        investment_log = []                             # Track all transactions
        add_funds_needed = False                        # Flag if more cash needed
        add_funds_dates = []                            # Dates when funds were insufficient

        # Step 6: Ensure stock data is sorted chronologically
        stock_data = stock_data.sort_index()

        # Step 7: Execute investment strategy based on interval type
        if interval == "single_shot":
            # Single shot strategy: invest all allocated money at first date
            
            # Step 7a: Get the first available date and prices
            first_date = stock_data.index[0]
            row = stock_data.loc[first_date]
            
            # Step 7b: Process each ticker for single shot investment
            for idx, ticker in enumerate(tickers):
                price = row[ticker]
                
                # Step 7c: Skip if price data is not available
                if np.isnan(price):
                    investment_log.append(
                        f"{first_date.date()}: No price data for {ticker}, could not invest."
                    )
                    add_funds_needed = True
                    add_funds_dates.append(
                        (str(first_date.date()), ticker, price, amounts[idx])
                    )
                    continue
                    
                # Step 7d: Calculate shares to buy with allocated amount
                allocated = amounts[idx]
                if total_cash >= allocated and allocated >= price:
                    shares_to_buy = allocated // price  # Integer division for whole shares
                    if shares_to_buy > 0:
                        # Step 7e: Execute purchase
                        cost = shares_to_buy * price
                        holdings[ticker] += shares_to_buy
                        total_cash -= cost
                        investment_log.append(
                            f"{first_date.date()}: Bought {shares_to_buy:.2f} shares of {ticker} at ${price:.2f} (cost: ${cost:.2f})"
                        )
                    else:
                        # Step 7f: Insufficient allocated funds for even one share
                        investment_log.append(
                            f"{first_date.date()}: Not enough allocated cash to buy {ticker} at ${price:.2f}. Allocated: ${allocated:.2f}"
                        )
                        add_funds_needed = True
                        add_funds_dates.append(
                            (str(first_date.date()), ticker, price, allocated)
                        )
                else:
                    # Step 7g: Insufficient total cash
                    investment_log.append(
                        f"{first_date.date()}: Not enough total cash to buy {ticker} at ${price:.2f}. Allocated: ${allocated:.2f}, Available: ${total_cash:.2f}"
                    )
                    add_funds_needed = True
                    add_funds_dates.append(
                        (str(first_date.date()), ticker, price, total_cash)
                    )
            # No further purchases on subsequent dates in single shot mode
        else:
            # Step 8: Dollar Cost Averaging (DCA) or other interval investment strategy
            # Invest available cash at each time period across all dates
            for date, row in stock_data.iterrows():
                for i, ticker in enumerate(tickers):
                    price = row[ticker]
                    
                    # Step 8a: Skip if price data unavailable
                    if np.isnan(price):
                        continue  # skip if price is NaN
                        
                    # Step 8b: Invest as much cash as possible for this ticker at this date
                    if total_cash >= price:
                        shares_to_buy = total_cash // price  # Buy maximum whole shares possible
                        if shares_to_buy > 0:
                            cost = shares_to_buy * price
                            holdings[ticker] += shares_to_buy
                            total_cash -= cost
                            investment_log.append(
                                f"{date.date()}: Bought {shares_to_buy:.2f} shares of {ticker} at ${price:.2f} (cost: ${cost:.2f})"
                            )
                    else:
                        # Step 8c: Insufficient funds - log the issue
                        add_funds_needed = True
                        add_funds_dates.append(
                            (str(date.date()), ticker, price, total_cash)
                        )
                        investment_log.append(
                            f"{date.date()}: Not enough cash to buy {ticker} at ${price:.2f}. Available: ${total_cash:.2f}. Please add more funds."
                        )

        # Step 9: Calculate final portfolio value and performance metrics
        final_prices = stock_data.iloc[-1]  # Get latest prices for all tickers
        total_value = 0.0
        returns = {}                        # Absolute returns per ticker
        total_invested_per_stock = {}       # Total amount invested per ticker
        percent_allocation_per_stock = {}   # Percentage of portfolio per ticker
        percent_return_per_stock = {}       # Return percentage per ticker
        total_invested = 0.0               # Total amount actually invested
        
        # Step 10: Calculate investment amounts per stock based on strategy
        for idx, ticker in enumerate(tickers):
            # Calculate how much was actually invested in this stock
            if interval == "single_shot":
                # Step 10a: Single shot - only one purchase at first date
                first_date = stock_data.index[0]
                price = stock_data.loc[first_date][ticker]
                shares_bought = holdings[ticker]
                invested = shares_bought * price
            else:
                # Step 10b: DCA - sum all purchases from the transaction log
                invested = 0.0
                for log in investment_log:
                    if f"shares of {ticker}" in log and "Bought" in log:
                        # Extract cost from log string using string parsing
                        try:
                            cost_str = log.split("(cost: $")[-1].split(")")[0]
                            invested += float(cost_str)
                        except Exception:
                            pass  # Skip if parsing fails
                            
            # Step 10c: Store investment amount and update total
            total_invested_per_stock[ticker] = invested
            total_invested += invested
            
        # Step 11: Calculate performance metrics for each ticker
        for ticker in tickers:
            invested = total_invested_per_stock[ticker]
            holding_value = holdings[ticker] * final_prices[ticker]  # Current value of holdings
            returns[ticker] = holding_value - invested               # Absolute return/loss
            total_value += holding_value                            # Add to total portfolio value
            # Step 11a: Calculate percentage allocation (how much of total invested went to this ticker)
            percent_allocation_per_stock[ticker] = (
                (invested / total_invested * 100) if total_invested > 0 else 0.0
            )
            # Step 11b: Calculate percentage return (gain/loss as percentage of invested amount)
            percent_return_per_stock[ticker] = (
                ((holding_value - invested) / invested * 100) if invested > 0 else 0.0
            )
            
        # Step 12: Add remaining cash to total portfolio value
        total_value += total_cash  # Add remaining uninvested cash

        # Step 13: Store comprehensive investment summary results
        self.investment_summary = {
            "holdings": holdings,                               # Shares owned per ticker
            "final_prices": final_prices.to_dict(),           # Latest prices
            "cash": total_cash,                               # Remaining cash
            "returns": returns,                               # Absolute returns per ticker
            "total_value": total_value,                       # Total portfolio value
            "investment_log": investment_log,                 # Transaction history
            "add_funds_needed": add_funds_needed,            # Whether more funds needed
            "add_funds_dates": add_funds_dates,              # Dates when funds insufficient
            "total_invested_per_stock": total_invested_per_stock,     # Amount invested per ticker
            "percent_allocation_per_stock": percent_allocation_per_stock, # Allocation percentages
            "percent_return_per_stock": percent_return_per_stock,     # Return percentages
        }
        
        # Step 14: Update available cash in system state
        self.available_cash = total_cash

        # Step 15: Performance comparison with SPY (S&P 500 benchmark)
        # This section compares portfolio performance against the market benchmark
        
        # Step 15a: Fetch SPY (S&P 500 ETF) data for benchmark comparison
        spy_ticker = "SPY"
        spy_prices = None
        try:
            spy_prices = yf.download(
                spy_ticker,
                period=f"{len(stock_data)//4}y" if len(stock_data) > 4 else "1y",
                interval="3mo",
                start=stock_data.index[0],     # Same start date as portfolio
                end=stock_data.index[-1],      # Same end date as portfolio
            )["Close"]
            
            # Step 15b: Align SPY prices to portfolio dates for accurate comparison
            spy_prices = spy_prices.reindex(stock_data.index, method="ffill")
        except Exception as e:
            # Step 15c: Handle SPY data fetch errors gracefully
            print("Error fetching SPY data:", e)
            spy_prices = pd.Series([None] * len(stock_data), index=stock_data.index)

        # Step 16: Simulate investing the same total amount in SPY for comparison
        spy_shares = 0.0        # SPY shares owned in benchmark portfolio
        spy_cash = total_invested   # Start with same total investment amount
        spy_invested = 0.0      # Track actual SPY investment amount
        spy_investment_log = [] # Log SPY transactions
        
        if interval == "single_shot":
            # Step 16a: Single shot SPY investment (same as portfolio strategy)
            first_date = stock_data.index[0]
            spy_price = spy_prices.loc[first_date]
            if isinstance(spy_price, pd.Series):
                spy_price = spy_price.iloc[0]  # Extract scalar value if Series
            if not pd.isna(spy_price):
                spy_shares = spy_cash // spy_price  # Buy maximum whole SPY shares
                spy_invested = spy_shares * spy_price
                spy_cash -= spy_invested
                spy_investment_log.append(
                    f"{first_date.date()}: Bought {spy_shares:.2f} shares of SPY at ${spy_price:.2f} (cost: ${spy_invested:.2f})"
                )
        else:
            # Step 16b: Dollar Cost Averaging into SPY (matching portfolio strategy)
            dca_amount = total_invested / len(stock_data)  # Equal investment per period
            for date in stock_data.index:
                spy_price = spy_prices.loc[date]
                if isinstance(spy_price, pd.Series):
                    spy_price = spy_price.iloc[0]  # Extract scalar value
                if not pd.isna(spy_price):
                    shares = dca_amount // spy_price    # Shares to buy this period
                    cost = shares * spy_price
                    spy_shares += shares
                    spy_cash -= cost
                    spy_invested += cost
                    spy_investment_log.append(
                        f"{date.date()}: Bought {shares:.2f} shares of SPY at ${spy_price:.2f} (cost: ${cost:.2f})"
                    )

        # Step 17: Build performance comparison data array
        # Creates time series data showing portfolio vs SPY performance over time
        performanceData = []
        running_holdings = holdings.copy()  # Current portfolio holdings
        running_cash = total_cash          # Current cash position
        
        for date in stock_data.index:
            # Step 17a: Calculate portfolio value at each historical date
            port_value = (
                sum(
                    running_holdings[t] * stock_data.loc[date][t]  # shares * price at date
                    for t in tickers
                    if not pd.isna(stock_data.loc[date][t])       # Skip NaN prices
                )
                # Note: Cash not included in historical performance (only final value)
            )
            
            # Step 17b: Calculate SPY benchmark value at same date
            spy_price = spy_prices.loc[date]
            if isinstance(spy_price, pd.Series):
                spy_price = spy_price.iloc[0]
            spy_val = (
                spy_shares * spy_price + spy_cash if not pd.isna(spy_price) else None
            )
            
            # Step 17c: Store performance data point for charting
            performanceData.append(
                {
                    "date": str(date.date()),                                    # Date as string
                    "portfolio": float(port_value) if port_value is not None else None,  # Portfolio value
                    "spy": float(spy_val) if spy_val is not None else None,      # SPY benchmark value
                }
            )

        # Step 18: Add performance data to investment summary
        self.investment_summary["performanceData"] = performanceData

        # Step 19: Compose summary message for user display
        if add_funds_needed:
            # Step 19a: Create message indicating insufficient funds
            msg = "Some investments could not be made due to insufficient funds. Please add more funds to your wallet.\n"
            for d, t, p, c in add_funds_dates:
                msg += f"On {d}, not enough cash for {t}: price ${p:.2f}, available ${c:.2f}\n"
        else:
            # Step 19b: Create success message
            msg = "All investments were made successfully.\n"
            
        # Step 19c: Add portfolio performance summary to message
        msg += f"\nFinal portfolio value: ${total_value:.2f}\n"
        msg += "Returns by ticker (percent and $):\n"
        for ticker in tickers:
            percent = percent_return_per_stock[ticker]
            abs_return = returns[ticker]
            msg += f"{ticker}: {percent:.2f}% (${abs_return:.2f})\n"

        # Step 20: Add tool message to conversation history
        # This confirms the data extraction was completed successfully
        self.messages.append(
            ToolMessage(
                role="tool",
                id=str(uuid.uuid4()),
                content="The relevant details had been extracted",
                tool_call_id=self.messages[-1].tool_calls[0].id,
            )
        )

        # Step 21: Add assistant message requesting chart/table rendering
        # This triggers the UI to display charts and allocation tables
        self.messages.append(
            AssistantMessage(
                role="assistant",
                tool_calls=[
                    {
                        "id": str(uuid.uuid4()),
                        "type": "function",
                        "function": {
                            "name": "render_standard_charts_and_table",
                            "arguments": json.dumps(
                                {"investment_summary": self.investment_summary}
                            ),
                        },
                    }
                ],
                id=str(uuid.uuid4()),
            )
        )
        
        # Step 22: Update UI to show completion of cash allocation step
        index = len(self.tool_logs) - 1
        self.emit_event(
            StateDeltaEvent(
                type=EventType.STATE_DELTA,
                delta=[
                    {
                        "op": "replace",
                        "path": f"/tool_logs/{index}/status",
                        "value": "completed",
                    }
                ],
            )
        )
        await asyncio.sleep(0)
        
        # Step 23: Proceed to insights generation step
        return InsightsEvent(input=self.messages)

    @step
    async def insights_function(self, ctx: Context, ev: InsightsEvent) -> InsightsEvent:
        """
        Fourth step: Generate AI-powered insights about the investment portfolio.
        Uses GPT to create bull (positive) and bear (negative) insights for each stock.
        """
        try: 
            # Step 1: Initialize progress tracking for insights generation
            tool_log_id = str(uuid.uuid4())
            self.tool_logs.append(
                {
                    "id": tool_log_id,
                    "message": "Extracting key insights",
                    "status": "processing",
                }
            )
            
            # Step 2: Update UI to show insights generation progress
            self.emit_event(
                StateDeltaEvent(
                    type=EventType.STATE_DELTA,
                    delta=[
                        {
                            "op": "add",
                            "path": "/tool_logs/-",
                            "value": {
                                "message": "Extracting key insights",
                                "status": "processing",
                                "id": tool_log_id,
                            },
                        }
                    ],
                )
            )
            await asyncio.sleep(0)
            
            # Step 3: Extract ticker symbols from previous analysis
            args = self.be_arguments
            tickers = args.get("ticker_symbols", [])

            # Step 4: Call GPT model to generate investment insights
            # Uses insights_prompt (system prompt) and ticker list to generate bull/bear analysis
            response = self.llm.chat.completions.create(
                model="gpt-4.1-mini",
                messages=[
                    {"role": "system", "content": insights_prompt},  # AI instructions for generating insights
                    {"role": "user", "content": json.dumps(tickers)},  # Ticker symbols as input
                ],
                tools=[generate_insights],  # Function schema for insights generation
            )
            
            # Step 5: Process AI response and integrate insights into existing data
            if response.choices[0].finish_reason == "tool_calls":
                # Step 5a: Extract existing chart arguments from previous assistant message
                args_dict = json.loads(self.messages[-1].tool_calls[0].function.arguments)

                # Step 5b: Add the generated insights to the chart arguments
                # This merges the insights with the investment summary data
                args_dict["insights"] = json.loads(
                    response.choices[0].message.tool_calls[0].function.arguments
                )

                # Step 5c: Update the assistant message with enhanced arguments (summary + insights)
                self.messages[-1].tool_calls[0].function.arguments = json.dumps(args_dict)
            else:
                # Step 5d: Handle case where AI didn't generate insights via function calling
                self.insights = {}
                
            # Step 6: Update UI to show completion of insights generation
            index = len(self.tool_logs) - 1
            self.emit_event(
                StateDeltaEvent(
                    type=EventType.STATE_DELTA,
                    delta=[
                        {
                            "op": "replace",
                            "path": f"/tool_logs/{index}/status",
                            "value": "completed",
                        }
                    ],
                )
            )
            await asyncio.sleep(0)
            
            # Step 7: End workflow - return final results with insights
            return StopEvent(result=self.messages)
        except Exception as e:
            # Step 8: Handle errors in insights generation gracefully
            print(e, "error in insights_function")
            return StopEvent(result=self.messages)


# Function schema definitions for OpenAI function calling
# These schemas define the structure and parameters for AI function calls

# Schema for extracting investment data from user queries
extract_relevant_data_from_user_prompt = {
    "type": "function",
    "function": {
        "name": "extract_relevant_data_from_user_prompt",
        "description": "Gets the data like ticker symbols, amount of dollars to be invested, interval of investment.",
        "parameters": {
            "type": "object",
            "properties": {
                # Stock ticker symbols (e.g., ['AAPL', 'GOOGL', 'TSLA'])
                "ticker_symbols": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "description": "A stock ticker symbol, e.g. 'AAPL', 'GOOGL'.",
                    },
                    "description": "A list of stock ticker symbols, e.g. ['AAPL', 'GOOGL'].",
                },
                # Investment start date in YYYY-MM-DD format
                "investment_date": {
                    "type": "string",
                    "description": "The date of investment, e.g. '2023-01-01'.",
                },
                # Investment amounts per ticker (parallel to ticker_symbols array)
                "amount_of_dollars_to_be_invested": {
                    "type": "array",
                    "items": {
                        "type": "number",
                        "description": "The amount of dollars to be invested, e.g. 10000.",
                    },
                    "description": "The amount of dollars to be invested, e.g. [10000, 20000, 30000].",
                },
                # Investment strategy: single_shot (lump sum) or DCA intervals
                "interval_of_investment": {
                    "type": "string",
                    "description": "The interval of investment, e.g. '1d', '5d', '1mo', '3mo', '6mo', '1y'. If the user did not specify the interval, then assume it as 'single_shot'.",
                },
                # Whether to add to existing portfolio or create sandbox simulation
                "to_be_added_in_portfolio": {
                    "type": "boolean",
                    "description": "True if the user wants to add it to the current portfolio, false for the sandbox portfolio.",
                },
            },
            # Required fields that AI must extract from user query
            "required": [
                "ticker_symbols",
                "investment_date",
                "amount_of_dollars_to_be_invested",
                "to_be_added_in_portfolio",
            ],
        },
    },
}


# Schema for generating investment insights (bull/bear analysis)
generate_insights = {
    "type": "function",
    "function": {
        "name": "generate_insights",
        "description": "Generate positive (bull) and negative (bear) insights for a stock or portfolio.",
        "parameters": {
            "type": "object",
            "properties": {
                # Positive/bullish insights about the investment
                "bullInsights": {
                    "type": "array",
                    "description": "A list of positive insights (bull case) for the stock or portfolio.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {
                                "type": "string",
                                "description": "Short title for the positive insight.",
                            },
                            "description": {
                                "type": "string",
                                "description": "Detailed description of the positive insight.",
                            },
                            "emoji": {
                                "type": "string",
                                "description": "Emoji representing the positive insight.",
                            },
                        },
                        "required": ["title", "description", "emoji"],
                    },
                },
                # Negative/bearish insights about the investment
                "bearInsights": {
                    "type": "array",
                    "description": "A list of negative insights (bear case) for the stock or portfolio.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {
                                "type": "string",
                                "description": "Short title for the negative insight.",
                            },
                            "description": {
                                "type": "string",
                                "description": "Detailed description of the negative insight.",
                            },
                            "emoji": {
                                "type": "string",
                                "description": "Emoji representing the negative insight.",
                            },
                        },
                        "required": ["title", "description", "emoji"],
                    },
                },
            },
            "required": ["bullInsights", "bearInsights"],
        },
    },
}


# Utility functions for converting OpenAI tool call formats
# These functions handle the conversion between different tool call representations

def convert_tool_call_for_model(tc):
    """
    Convert OpenAI tool call to model-compatible format.
    Used for internal model processing.
    """
    return {
        "id": tc.id,
        "name": tc.function.name,
        "args": json.loads(tc.function.arguments),  # Parse JSON arguments
    }


def convert_tool_call(tc):
    """
    Convert OpenAI tool call to standard function call format.
    Used for message history and workflow communication.
    """
    return {
        "id": tc.id,
        "type": "function",
        "function": {
            "name": tc.function.name,
            "arguments": tc.function.arguments,  # Keep arguments as JSON string
        },
    }
