# User guide

## 1. Open data

Upload a CSV or Excel file, press **Try the sample data**, or open a table under
**Database**. Your file is never changed: every step works on a copy, and **Back to
original** undoes everything. The bottom of the sidebar always shows which dataset is open
and whether it was changed.

## 2. Check and prepare (Data)

| Page | What to do there |
|---|---|
| Upload | Look at the first rows, choose the sheet, open another file or close the dataset |
| Data Quality | See missing values, duplicates, mixed types and other problems; see the history of your changes; download both |
| Cleaning > Convert types | Turn text into dates, amounts or percentages. You see a preview and every value that fails before you apply it |
| Cleaning > Clean data | Choose the steps. The report says exactly what changed. Duplicates are only removed when you press the button: two identical sales can both be real |

Check **Columns** in the toolbar once for each file. The app finds revenue, dates and
customers by name, and a wrong column gives wrong figures.

## 3. Understand

| Page | Answers |
|---|---|
| Overview | The whole business on one screen: figures, trend, top products, findings, short forecast |
| Sales | What was sold, where and when, and why revenue changed |
| Products | Strongest and weakest items, concentration (ABC), growth and returns |
| Finance | The steps from revenue to profit, margins, and what cannot be calculated |
| Customers | Who the best customers are, who may leave, who comes back |
| Forecasting | What the coming periods could bring, which days were unusual |
| Explore | Any numeric column by any step and group; distributions and statistics |
| AI Copilot | Questions in plain English. The calculation behind each answer is shown |
| SQL Copilot | Questions as SQL. Read the query, then run it |
| Executive Reports | Everything in one PDF or Excel file |
| Settings | What is set up; with accounts: saved datasets, password, users |

### Toolbar

- All analysis pages share one toolbar. A filter stays active when you change the page.
- The app starts with the **last 12 full months** and compares them with the 12 months
  before. If the data does not cover both, it starts with all data and says "No earlier data".
- Every active filter is a chip; click it to remove the filter. **Reset** removes them all.
- Forecasting uses the whole past up to the end of the period, because a forecast needs it.
  Custom dates also set the start.

### Click on charts

- **A bar** filters the whole page to that market, category or product. Click it again to
  undo it. The other bars stay visible in a lighter colour.
- **A point of a trend** opens that month, week or day. Its chip leads back.
- On Sales, the clicks form a path such as *All > UAE > Backpack*, down to the order lines.
  Click an earlier step to go back.
- The icon next to a figure shows the exact value, formula, periods and columns.

### Ask AI and Export

- **Ask AI** opens the Copilot with a question. It uses the period and filters of the page.
  What the question names itself comes first, such as "in 2024" or "all time". Every answer
  states what it covers.
- SQL Copilot always reads the complete dataset.
- **Export** gives the page as Excel or the filtered rows as CSV. The Excel file states the
  period and the filters; the CSV file has the period and "filtered" in its name.

## 4. Read the figures correctly

- **Revenue is net:** returns reduce it. Gross profit only knows product costs.
- **A forecast is an estimate.** Look at the range and the test error, not only the line.
- **"Unusual" is not "wrong".** It is a reason to look.
- **Suggestions are ideas**, not proven effects.
- Something that cannot be calculated is explained instead of shown as 0.

## A demonstration in ten minutes

1. **Try the sample data** (an invented shop): *Overview* compares 2025 with 2024.
2. *Sales*: click UAE, then Backpack, then a month. *Finance*: from revenue to margin.
3. *Customers*: segments and customers at risk.
4. *Forecasting > Unusual values*: find the promotion of 12 to 14 May 2025.
5. *AI Copilot* (offline): "Top 5 products by revenue in 2025", then show the calculation.
6. *SQL Copilot*: ask for monthly sales, run the query, then type `DROP TABLE dataset` and
   show that it is refused.
7. *Executive Reports*: create the report and open the PDF.
