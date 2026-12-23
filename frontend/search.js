document.addEventListener('DOMContentLoaded', () => {
  // Создаем выпадающий блок один раз прямо в body
  const dropdown = document.createElement('div');
  dropdown.className = 'autocomplete-dropdown';
  dropdown.style.cssText = `
    position: fixed !important;
    background-color: var(--bg-card) !important;
    border: 1px solid var(--border-color) !important;
    border-radius: 8px !important;
    max-height: 280px !important;
    overflow-y: auto !important;
    z-index: 999999 !important;
    display: none;
    box-shadow: 0 10px 25px rgba(0,0,0,0.3) !important;
  `;
  document.body.appendChild(dropdown);

  let currentFocus = -1;
  let abortController = null;
  let activeInput = null;

  let timeout;

  function closeDropdown() {
    clearTimeout(timeout);
    abortController?.abort();
    activeInput = null;
    currentFocus = -1;
    dropdown.style.display = 'none';
  }

  function updateDropdownPosition(input) {
    if (!input) return;
    
    // Ищем родительский контейнер .search-bar или .catalog-search, чтобы дропдаун был по ширине всей строки поиска
    const searchBarContainer = input.closest('.search-bar') || input.closest('.catalog-search') || input;
    const rect = searchBarContainer.getBoundingClientRect();
    
    dropdown.style.top = `${rect.bottom + 6}px`;
    dropdown.style.left = `${rect.left}px`;
    dropdown.style.width = `${rect.width}px`;
  }

  async function fetchSuggestions(query, input) {
    abortController = new AbortController();
    const { signal } = abortController;
    activeInput = input;
    updateDropdownPosition(input);
    dropdown.innerHTML = '<div style="padding: 12px 16px; color: var(--text-muted); font-size: 0.85rem;">Поиск...</div>';
    dropdown.style.display = 'block';

    try {
      const list = await EcoAPI.getWaste({ search: query }, { signal });
      if (signal.aborted || !input.isConnected) return;

      if (list.length === 0) {
        dropdown.innerHTML = '<div style="padding: 12px 16px; color: var(--text-muted); font-size: 0.85rem;">Ничего не найдено</div>';
        dropdown.style.display = 'block';
        return;
      }

      const itemsToRender = list.slice(0, 6);
      currentFocus = -1;

      dropdown.innerHTML = itemsToRender.map((item, index) => `
        <a href="waste.html?id=${item.id}" class="autocomplete-item" data-index="${index}" style="
          padding: 12px 16px;
          display: flex;
          justify-content: space-between;
          align-items: center;
          cursor: pointer;
          color: var(--text-main);
          text-decoration: none;
          font-size: 0.9rem;
          border-bottom: 1px solid var(--border-color);
          background-color: transparent;
        ">
          <span>${escapeHtml(item.name)}</span>
          <span style="font-size: 0.75rem; color: var(--text-muted); background: var(--bg-card-hover); padding: 2px 8px; border-radius: 4px;">${escapeHtml(item.category)}</span>
        </a>
      `).join('');

      updateDropdownPosition(input);
      dropdown.style.display = 'block';

      const links = dropdown.querySelectorAll('.autocomplete-item');
      links.forEach((link, idx) => {
        link.addEventListener('mouseenter', () => {
          currentFocus = idx;
          updateActiveItem(links);
        });
        link.addEventListener('mouseleave', () => {
          link.style.backgroundColor = 'transparent';
        });
      });

    } catch (err) {
      if (err.name === 'AbortError') return;
      console.warn('Ошибка автокомплита:', err);
      dropdown.style.display = 'none';
    }
  }

  function updateActiveItem(links) {
    links.forEach((link, idx) => {
      if (idx === currentFocus) {
        link.style.backgroundColor = 'var(--bg-card-hover)';
      } else {
        link.style.backgroundColor = 'transparent';
      }
    });
  }

  const searchInputs = '.search-bar__input, .catalog-search__input';
  document.addEventListener('input', (event) => {
    const input = event.target;
    if (!input.matches(searchInputs)) return;
    closeDropdown();
    const query = input.value.trim();
    if (query.length >= 2) {
      timeout = setTimeout(() => fetchSuggestions(query, input), 200);
    }
  });

  document.addEventListener('submit', closeDropdown);
  document.addEventListener('focusin', (event) => {
    if (!event.target.matches(searchInputs) && !dropdown.contains(event.target)) closeDropdown();
  });

  window.addEventListener('resize', () => {
    if (dropdown.style.display === 'block' && activeInput) updateDropdownPosition(activeInput);
  });
  window.addEventListener('scroll', () => {
    if (dropdown.style.display === 'block' && activeInput) updateDropdownPosition(activeInput);
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeDropdown();
      return;
    }
    const links = dropdown.querySelectorAll('.autocomplete-item');
    if (e.target !== activeInput || !links.length || dropdown.style.display === 'none') return;

    if (e.key === 'ArrowDown') {
      currentFocus++;
      if (currentFocus >= links.length) currentFocus = 0;
      updateActiveItem(links);
      e.preventDefault();
    } else if (e.key === 'ArrowUp') {
      currentFocus--;
      if (currentFocus < 0) currentFocus = links.length - 1;
      updateActiveItem(links);
      e.preventDefault();
    } else if (e.key === 'Enter') {
      if (currentFocus > -1 && links[currentFocus]) {
        e.preventDefault();
        window.location.href = links[currentFocus].href;
      }
    }
  });

  document.addEventListener('click', (e) => {
    if (!dropdown.contains(e.target) && !e.target.matches(searchInputs)) {
      closeDropdown();
    }
  });
});