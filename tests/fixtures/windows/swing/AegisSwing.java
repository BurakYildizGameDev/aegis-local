import javax.swing.*;

public final class AegisSwing {
    public static void main(String[] args) {
        SwingUtilities.invokeLater(() -> {
            JFrame frame = new JFrame("AegisSwing");
            JMenuBar menuBar = new JMenuBar();
            menuBar.add(new JMenu("Dosya"));
            frame.setJMenuBar(menuBar);
            JPanel panel = new JPanel();
            panel.add(new JButton("Ayarlar..."));
            panel.add(new JTextField(12));
            panel.add(new JCheckBox("Seçenek"));
            frame.setContentPane(panel);
            frame.setDefaultCloseOperation(JFrame.EXIT_ON_CLOSE);
            frame.pack();
            frame.setLocationRelativeTo(null);
            frame.setVisible(true);
        });
    }
}
