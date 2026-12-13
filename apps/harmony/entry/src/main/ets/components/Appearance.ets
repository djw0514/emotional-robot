// Shared colors and native control styles. Keep the body text legible on both
// the pale page background and white form surfaces.
export class Colors {
  static readonly page: string = '#F3F8F5';
  static readonly surface: string = '#FFFFFF';
  static readonly ink: string = '#183A34';
  static readonly secondary: string = '#56716A';
  static readonly brand: string = '#136F5B';
  static readonly mint: string = '#DEF1E9';
  static readonly soft: string = '#EFF5F2';
  static readonly line: string = '#DCE9E2';
  static readonly amber: string = '#905421';
  static readonly peach: string = '#FFF0DC';
  static readonly danger: string = '#AA403C';
  static readonly rose: string = '#FCEDE9';
}

class ActionStyle implements AttributeModifier<ButtonAttribute> {
  private ink: string;
  private surface: string;

  constructor(ink: string, surface: string) {
    this.ink = ink;
    this.surface = surface;
  }

  applyNormalAttribute(button: ButtonAttribute): void {
    button.width('100%').height(48).fontSize(16).fontWeight(FontWeight.Medium)
      .fontColor(this.ink).backgroundColor(this.surface).borderRadius(15);
  }
}

class InputStyle implements AttributeModifier<TextInputAttribute> {
  applyNormalAttribute(field: TextInputAttribute): void {
    field.width('100%').height(48).fontSize(15).fontColor(Colors.ink)
      .placeholderColor(Colors.secondary).backgroundColor(Colors.soft)
      .padding({ left: 14, right: 14 }).borderRadius(13).caretColor(Colors.brand);
  }
}

class AreaStyle implements AttributeModifier<TextAreaAttribute> {
  applyNormalAttribute(field: TextAreaAttribute): void {
    field.width('100%').fontSize(15).fontColor(Colors.ink).placeholderColor(Colors.secondary)
      .padding(14).backgroundColor(Colors.soft).borderRadius(13).caretColor(Colors.brand);
  }
}

export const primaryAction: ActionStyle = new ActionStyle(Colors.surface, Colors.brand);
export const secondaryAction: ActionStyle = new ActionStyle(Colors.brand, Colors.mint);
export const dangerAction: ActionStyle = new ActionStyle(Colors.danger, Colors.rose);
export const inputStyle: InputStyle = new InputStyle();
export const areaStyle: AreaStyle = new AreaStyle();

@Builder
export function SectionTitle(title: string) {
  Text(title).fontSize(18).fontWeight(FontWeight.Bold).fontColor(Colors.ink)
}

@Builder
export function FieldLabel(label: string) {
  Text(label).fontSize(14).fontWeight(FontWeight.Medium).fontColor(Colors.ink).margin({ top: 4 })
}

@Component
export struct IconButton {
  icon: Resource = $r('app.media.ic_add');
  label: string = '';
  filled: boolean = false;
  action: () => void = (): void => {};

  build() {
    Button({ type: ButtonType.Circle }) {
      Image(this.icon).width(22).height(22)
        .accessibilityLevel('no')
    }
    .width(44).height(44).backgroundColor(this.filled ? Colors.brand : Colors.surface)
    .accessibilityText(this.label).onClick(() => { this.action(); })
  }
}

@Component
export struct PersonMark {
  @Prop name: string = '';
  @Prop roleplay: boolean = false;

  build() {
    Text(Array.from(this.name.trim())[0] || '心')
      .width(44).height(44).borderRadius(16).textAlign(TextAlign.Center)
      .fontSize(19).fontWeight(FontWeight.Bold)
      .fontColor(this.roleplay ? Colors.amber : Colors.brand)
      .backgroundColor(this.roleplay ? Colors.peach : Colors.mint).accessibilityLevel('no')
  }
}
