(function () {
    function parseSortValue(rawValue, type) {
        if (type === 'number') {
            if (rawValue === null || rawValue === undefined || rawValue === '') {
                return Number.NEGATIVE_INFINITY;
            }
            const parsed = Number(String(rawValue).replace(/[$,%\s]/g, '').replace(/,/g, ''));
            return Number.isFinite(parsed) ? parsed : Number.NEGATIVE_INFINITY;
        }
        return String(rawValue || '').toLowerCase();
    }

    function initTableSearchAndSort(config) {
        const table = document.getElementById(config.tableId);
        const tbody = document.getElementById(config.tbodyId);
        const searchInput = document.getElementById(config.searchInputId);
        if (!table || !tbody) {
            return;
        }

        const getRows = () => Array.from(tbody.querySelectorAll('tr'));

        const applySearch = () => {
            if (!searchInput) {
                return;
            }
            const query = searchInput.value.trim().toLowerCase();
            getRows().forEach((row) => {
                const haystack = row.dataset.search || '';
                row.style.display = !query || haystack.includes(query) ? '' : 'none';
            });
        };

        if (searchInput) {
            searchInput.addEventListener('input', applySearch);
        }

        const headers = table.querySelectorAll('th[data-sort-key]');
        headers.forEach((header) => {
            header.addEventListener('click', () => {
                const key = header.dataset.sortKey;
                const type = header.dataset.sortType || 'text';
                const currentDir = header.dataset.sortDir || 'none';
                const nextDir = currentDir === 'asc' ? 'desc' : 'asc';

                headers.forEach((otherHeader) => {
                    if (otherHeader !== header) {
                        otherHeader.dataset.sortDir = 'none';
                    }
                });
                header.dataset.sortDir = nextDir;

                const sortedRows = getRows().sort((a, b) => {
                    const aValue = parseSortValue(a.dataset[key], type);
                    const bValue = parseSortValue(b.dataset[key], type);
                    if (aValue < bValue) {
                        return nextDir === 'asc' ? -1 : 1;
                    }
                    if (aValue > bValue) {
                        return nextDir === 'asc' ? 1 : -1;
                    }
                    return 0;
                });

                sortedRows.forEach((row) => tbody.appendChild(row));
                applySearch();
            });
        });
    }


    function initInvestmentPageControls() {
        initTableSearchAndSort({
            tableId: 'account-performance-table',
            tbodyId: 'account-performance-tbody',
            searchInputId: 'account-performance-search',
        });

        initTableSearchAndSort({
            tableId: 'all-holdings-table',
            tbodyId: 'all-holdings-tbody',
            searchInputId: 'all-holdings-search',
        });

        // The flow drilldown dialog opens from drilldown-modal.js (UI-32).
    }

    window.initInvestmentPageControls = initInvestmentPageControls;
})();
