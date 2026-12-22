import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ui/main.dart';

Widget _recorderApp({
  String? errorText,
  void Function(String modifier, String key)? onChanged,
}) {
  return MaterialApp(
    home: Scaffold(
      body: Column(
        children: [
          TextButton(onPressed: () {}, child: const Text('Before')),
          ShortcutRecorderWidget(
            label: 'Read key',
            modifierKey: 'ctrl+alt',
            initialValue: 's',
            promptText: 'Press a key...',
            hintText: 'Activate, then press the new key combination',
            errorText: errorText,
            onChanged: onChanged ?? (_, __) {},
          ),
        ],
      ),
    ),
  );
}

void main() {
  testWidgets('the shortcut field is a named button with the shortcut as value',
      (tester) async {
    final semantics = tester.ensureSemantics();
    await tester.pumpWidget(_recorderApp());

    final field = find.bySemanticsLabel('Read key');
    expect(field, findsOneWidget);
    expect(
      tester.getSemantics(field),
      matchesSemantics(
        label: 'Read key',
        value: 'Ctrl + Alt + S',
        hint: 'Activate, then press the new key combination',
        isButton: true,
        isFocusable: true,
        hasTapAction: true,
        hasFocusAction: true,
      ),
    );
    // The keycaps are not read one by one
    expect(find.bySemanticsLabel('CTRL'), findsNothing);
    semantics.dispose();
  });

  testWidgets('an error of the shortcut is told on the field', (tester) async {
    final semantics = tester.ensureSemantics();
    await tester.pumpWidget(_recorderApp(errorText: 'Key already in use'));

    final node = tester.getSemantics(find.bySemanticsLabel('Read key'));
    expect(node.hint, 'Key already in use');
    expect(find.bySemanticsLabel('Key already in use'), findsNothing);
    semantics.dispose();
  });

  testWidgets('Tab moves through the shortcut field without recording',
      (tester) async {
    String? recorded;
    await tester
        .pumpWidget(_recorderApp(onChanged: (_, key) => recorded = key));

    // Tab to the button, then to the field: no recording yet
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    await tester.pump(const Duration(milliseconds: 250));
    expect(find.text('Press a key...'), findsNothing);

    // Enter starts recording
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    await tester.pump(const Duration(milliseconds: 250));
    expect(find.text('Press a key...'), findsOneWidget);

    // Tab leaves it without recording "tab"
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    await tester.pump(const Duration(milliseconds: 250));
    expect(recorded, isNull);
    expect(find.text('Press a key...'), findsNothing);

    // A recorded key keeps the focus on the field
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    await tester.pump(const Duration(milliseconds: 250));
    await tester.sendKeyEvent(LogicalKeyboardKey.keyK);
    await tester.pump(const Duration(milliseconds: 250));
    expect(recorded, 'k');
    expect(FocusManager.instance.primaryFocus?.context?.widget, isA<Focus>());
    expect(
      find.ancestor(
        of: find.byWidget(FocusManager.instance.primaryFocus!.context!.widget),
        matching: find.byType(ShortcutRecorderWidget),
      ),
      findsOneWidget,
    );
  });

  testWidgets('Material texts for screen readers follow the interface language',
      (tester) async {
    late MaterialLocalizations localizations;
    await tester.pumpWidget(MaterialApp(
      locale: const Locale('it'),
      supportedLocales: kSupportedLocales,
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      home: Builder(builder: (context) {
        localizations = MaterialLocalizations.of(context);
        return const SizedBox();
      }),
    ));
    expect(localizations.tabLabel(tabIndex: 1, tabCount: 5), 'Scheda 1 di 5');
  });
}
