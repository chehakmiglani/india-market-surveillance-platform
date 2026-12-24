-- One row per stock per day. Normally that is the EQ series; while NSE keeps a stock in the trade-for-trade
-- segment (BE) it trades only there, so BE is used on those days. Dropping them would leave gaps, and the
-- first day back in EQ would show months of price change as a single daily return.
select distinct on (trade_date, symbol)
    trade_date,
    symbol,
    isin,
    company_name,
    open,
    high,
    low,
    close,
    prev_close,
    volume,
    turnover,
    trades,
    deliv_qty,
    deliv_per,
    case when prev_close > 0 then close / prev_close - 1 end as raw_return
from {{ source('raw', 'equity_daily') }}
where series in ('EQ', 'BE')
order by trade_date, symbol, series desc   -- EQ first
