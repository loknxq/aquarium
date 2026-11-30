let aquariumId;
let currentChart;
let aquariumParams = [];

async function readJson(path) {
    const response = await apiFetch(path);
    const data = await response.json();
    if (response.status === 401) {
        window.location.href = '/login';
        throw new Error('Войдите в аккаунт');
    }
    if (!response.ok) throw new Error(apiErrorMessage(data));
    return data;
}

function showError(message) {
    const box = document.getElementById('errorMessage');
    box.textContent = message;
    box.style.display = 'block';
    setTimeout(() => { box.style.display = 'none'; }, 6000);
}

document.addEventListener('DOMContentLoaded', async () => {
    document.querySelectorAll('[data-tab]').forEach(button => {
        button.addEventListener('click', () => showTab(button.dataset.tab));
    });
    document.getElementById('saveMeasurement').addEventListener('click', addMeasurement);
    document.getElementById('applyFilter').addEventListener('click', () => loadMeasurements().catch(error => showError(error.message)));
    document.getElementById('exportData').addEventListener('click', () => {
        window.location.href = `/api/aquariums/${aquariumId}/export`;
    });
    try {
        await readJson('/api/user');
        aquariumId = encodeURIComponent(window.location.pathname.split('/').pop());
        const today = new Date();
        const localDate = new Date(today.getTime() - today.getTimezoneOffset() * 60000);
        document.getElementById('measurement_date').value = localDate.toISOString().slice(0, 10);
        await loadAquariumData();
        await loadMeasurements();
    } catch (error) {
        showError(error.message);
    }
});

async function loadAquariumData() {
    const aquarium = await readJson(`/api/aquariums/${aquariumId}`);
    document.getElementById('aquariumName').textContent = aquarium.name;
    aquariumParams = aquarium.parameters;
    const inputs = document.getElementById('parameters_inputs');
    const checkboxes = document.getElementById('param_checkboxes');
    inputs.replaceChildren();
    checkboxes.replaceChildren();
    const bounds = {
        temperature: [0, 45], ph: [0, 14], ammonia: [0, 10], nitrites: [0, 10],
        nitrates: [0, 200], gh: [0, 30], kh: [0, 30], salinity: [1, 1.04], calcium: [0, 600]
    };
    aquariumParams.forEach(parameter => {
        const group = document.createElement('div');
        group.className = 'form-group';
        const label = document.createElement('label');
        label.textContent = `${parameter.display_name} (${parameter.unit})`;
        const input = document.createElement('input');
        input.id = `measure-${parameter.id}`;
        label.htmlFor = input.id;
        input.type = 'number';
        input.step = 'any';
        input.dataset.param = parameter.name;
        input.className = 'form-control';
        input.placeholder = 'Введите значение';
        input.min = bounds[parameter.name]?.[0] ?? 0;
        if (bounds[parameter.name]) input.max = bounds[parameter.name][1];
        group.append(label, input);
        inputs.append(group);
        const checkLabel = document.createElement('label');
        checkLabel.className = 'checkbox-item';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.value = parameter.name;
        checkbox.className = 'param-checkbox';
        checkbox.checked = true;
        checkbox.addEventListener('change', () => loadMeasurements().catch(error => showError(error.message)));
        checkLabel.append(checkbox, document.createTextNode(` ${parameter.display_name} (${parameter.unit})`));
        checkboxes.append(checkLabel);
    });
    await loadRecommendations();
}

async function loadRecommendations() {
    const data = await readJson(`/api/recommendations/${aquariumId}`);
    const container = document.getElementById('recommendations');
    container.replaceChildren();
    if (!data.has_issues || !data.recommendations.length) return;
    const box = document.createElement('div');
    box.className = 'recommendations';
    const title = document.createElement('h4');
    title.textContent = 'Рекомендации по уходу';
    const list = document.createElement('ul');
    data.recommendations.forEach(text => {
        const item = document.createElement('li');
        item.textContent = text;
        list.append(item);
    });
    box.append(title, list);
    container.append(box);
}

async function loadMeasurements() {
    const start = document.getElementById('start_date').value;
    const end = document.getElementById('end_date').value;
    if (start && end && start > end) throw new Error('Дата начала не должна быть позже даты окончания');
    const selected = Array.from(document.querySelectorAll('.param-checkbox:checked')).map(item => item.value);
    const query = new URLSearchParams();
    if (start) query.set('start_date', start);
    if (end) query.set('end_date', end);
    if (selected.length) query.set('parameters', selected.join(','));
    const data = selected.length
        ? await readJson(`/api/aquariums/${aquariumId}/measurements_pivot?${query}`)
        : {data: [], parameters: []};
    updateTable(data);
    updateChart(data);
}

function updateTable(data) {
    const head = document.getElementById('tableHeader');
    const body = document.getElementById('tableBody');
    head.replaceChildren();
    body.replaceChildren();
    const heading = document.createElement('tr');
    ['Дата', ...data.parameters.map(p => `${p.display_name} (${p.unit})`)].forEach(text => {
        const cell = document.createElement('th');
        cell.scope = 'col';
        cell.textContent = text;
        heading.append(cell);
    });
    head.append(heading);
    data.data.forEach(row => {
        const tr = document.createElement('tr');
        [row.date, ...data.parameters.map(parameter => row[parameter.name] ?? '—')].forEach(value => {
            const cell = document.createElement('td');
            cell.textContent = String(value);
            tr.append(cell);
        });
        body.append(tr);
    });
}

function updateChart(data) {
    const notice = document.getElementById('chartNotice');
    if (typeof Chart === 'undefined') {
        notice.textContent = 'Библиотека графиков недоступна. Измерения можно посмотреть в таблице.';
        return;
    }
    notice.textContent = '';
    if (currentChart) currentChart.destroy();
    const colors = ['#0066cc', '#dc3545', '#28a745', '#ffc107', '#17a2b8', '#6f42c1', '#fd7e14', '#20c997'];
    currentChart = new Chart(document.getElementById('measurementChart'), {
        type: 'line',
        data: {
            labels: data.data.map(row => row.date),
            datasets: data.parameters.map((parameter, index) => ({
                label: parameter.display_name,
                data: data.data.map(row => row[parameter.name]),
                borderColor: colors[index % colors.length],
                backgroundColor: 'transparent',
                tension: 0.1,
                fill: false
            }))
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {legend: {position: 'bottom'}, tooltip: {mode: 'index', intersect: false}},
            scales: {x: {title: {display: true, text: 'Дата'}}, y: {title: {display: true, text: 'Значение'}}}
        }
    });
}

function showTab(tabId) {
    document.querySelectorAll('.tab-content').forEach(tab => tab.classList.toggle('active', tab.id === tabId));
    document.querySelectorAll('[data-tab]').forEach(tab => tab.classList.toggle('active', tab.dataset.tab === tabId));
    if (tabId === 'history-tab') loadMeasurements().catch(error => showError(error.message));
}

async function addMeasurement() {
    const date = document.getElementById('measurement_date').value;
    if (!date) return showError('Выберите дату');
    const values = {};
    for (const input of document.querySelectorAll('[data-param]')) {
        if (input.value === '') continue;
        const value = Number(input.value);
        if (!Number.isFinite(value) || !input.checkValidity()) {
            input.reportValidity();
            return showError(`Проверьте значение параметра ${input.dataset.param}`);
        }
        values[input.dataset.param] = value;
    }
    if (!Object.keys(values).length) return showError('Введите хотя бы одно значение');
    const button = document.getElementById('saveMeasurement');
    button.disabled = true;
    try {
        const response = await apiFetch(`/api/aquariums/${aquariumId}/measurements`, {
            method: 'POST',
            body: new URLSearchParams({date_str: date, values: JSON.stringify(values)})
        });
        const result = await response.json();
        if (!response.ok) throw new Error(apiErrorMessage(result));
        await loadRecommendations();
        await loadMeasurements();
        showTab('history-tab');
    } catch (error) {
        showError(error.message);
    } finally {
        button.disabled = false;
    }
}
