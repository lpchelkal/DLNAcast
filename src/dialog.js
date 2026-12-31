ObjC.import('AppKit')

function run(args) {
    const [mode, prompt, ...items] = args
    const app = $.NSApplication.sharedApplication
    // osascript starts as a background process when launched from Terminal.
    app.setActivationPolicy($.NSApplicationActivationPolicyAccessory)
    const alert = $.NSAlert.alloc.init
    alert.messageText = 'DLNAcast'
    const next = mode === 'next'
    const resume = mode === 'resume'
    const custom = {
        devices: ['Выбрать', 'Отмена'],
        profile: ['Применить', 'Настроить вручную', 'Отмена'],
        edit: ['Далее', 'Отмена'],
        retry: ['Повторить', 'Отмена'],
        missing: ['Повторить', 'Найти другой', 'Отмена']
    }
    const buttons = custom[mode] || (resume ? ['Продолжить', 'С начала', 'Отмена']
        : next ? ['Смотреть', 'Завершить'] : ['Далее', 'Отмена'])
    buttons.forEach(title => alert.addButtonWithTitle(title))
    alert.buttons.lastObject.keyEquivalent = '\u001b'

    const width = Math.min(540, $.NSScreen.mainScreen.visibleFrame.size.width - 120)
    const single = resume || (next && items.length === 1)
    const label = $.NSTextField.wrappingLabelWithString(single ? prompt + '\n\n' + items[0] : prompt)
    const bounds = $.NSMakeRect(0, 0, width, 10000)
    const height = Math.ceil(label.cell.cellSizeForBounds(bounds).height) + 6
    const panel = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, width, height))
    let list, editor, bottom = 0
    if (mode === 'edit') {
        const rect = $.NSMakeRect(0, 0, width, 245)
        const scroll = $.NSScrollView.alloc.initWithFrame(rect)
        editor = $.NSTextView.alloc.initWithFrame(rect)
        editor.richText = false
        editor.automaticQuoteSubstitutionEnabled = false
        editor.automaticDashSubstitutionEnabled = false
        editor.font = $.NSFont.userFixedPitchFontOfSize(13)
        editor.string = items[0]
        scroll.hasVerticalScroller = true
        scroll.documentView = editor
        panel.addSubview(scroll)
        bottom = 255
        panel.setFrameSize($.NSMakeSize(width, height + bottom))
    } else if (!single && items.length) {
        const cell = $.NSButtonCell.alloc.init
        cell.setButtonType($.NSRadioButton)
        cell.wraps = true
        cell.lineBreakMode = $.NSLineBreakByWordWrapping
        const rect = $.NSMakeRect(0, 0, width - 20, 10000)
        list = $.NSMatrix.alloc.initWithFrameModePrototypeNumberOfRowsNumberOfColumns(
            rect, $.NSRadioModeMatrix, cell, items.length, 1)
        list.drawsBackground = false
        list.drawsCellBackground = false
        let rowHeight = 24
        items.forEach((text, i) => {
            const row = list.cellAtRowColumn(i, 0)
            row.title = text
            rowHeight = Math.max(rowHeight, Math.ceil(row.cellSizeForBounds(rect).height) + 6)
        })
        list.cellSize = $.NSMakeSize(width - 20, rowHeight)
        list.sizeToCells
        list.selectCellAtRowColumn(0, 0)
        const visible = Math.min(270, list.frame.size.height)
        const scroll = $.NSScrollView.alloc.initWithFrame($.NSMakeRect(0, 0, width, visible))
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = list.frame.size.height > visible
        scroll.documentView = list
        list.scrollCellToVisibleAtRowColumn(0, 0)
        panel.addSubview(scroll)
        bottom = visible + 10
        panel.setFrameSize($.NSMakeSize(width, height + bottom))
    }
    label.frame = $.NSMakeRect(0, bottom, width, height)
    panel.addSubview(label)
    alert.accessoryView = panel
    alert.layout
    const win = alert.window
    win.collectionBehavior = $.NSWindowCollectionBehaviorMoveToActiveSpace |
        $.NSWindowCollectionBehaviorFullScreenAuxiliary
    win.level = $.NSFloatingWindowLevel
    app.activateIgnoringOtherApps(true)
    win.center
    win.makeKeyAndOrderFront(null)
    const index = alert.runModal - 1000
    if (editor) return index === 0 ? ObjC.unwrap(editor.string) : ''
    if (!single && !list) return index >= 0 && index < buttons.length - 1 ? index + 1 : 0
    if (resume) return buttons[index] || 'Отмена'
    return index === 0 ? (single ? 1 : Number(list.selectedRow) + 1) : 0
}
